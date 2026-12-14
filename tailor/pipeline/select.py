"""Step 4: choose and order content. Plain code, no LLM.

Roles stay in date order. Bullets inside each role, projects, skills, and
skills lines are ordered by relevance. Skills are deduplicated, and every
skill in the output must come from the master resume or your approvals.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from tailor.config import Settings
from tailor.models import (
    BulletStatus,
    Decision,
    Issue,
    MasterResume,
    MissingSkill,
    Skill,
    TailoredBullet,
)
from tailor.pipeline.match import Matcher, impact_score, score_bullets, score_projects, score_skills

_COMPLIANCE_HINTS = ("compliance", "grc", "governance", "risk", "framework", "standard")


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
    policy_dropped_ids: list[str] = field(default_factory=list)
    project_scores: dict[str, float] = field(default_factory=dict)
    skill_scores: dict[str, float] = field(default_factory=dict)
    ranked_terms: list[str] = field(default_factory=list)  # for bolding, most relevant first


def place_approved(item: MissingSkill, master: MasterResume) -> str:
    """Pick the skills line an approved item belongs on. The user can change it."""
    cats = [c for c in master.order.skill_categories if c not in master.order.pinned_last]
    if not cats:
        return master.order.skill_categories[0] if master.order.skill_categories else "Skills"
    if item.kind == "framework":
        for c in cats:
            if any(h in c.lower() for h in _COMPLIANCE_HINTS):
                return c
    words = set(_loose(item.term).split())
    best, best_overlap = cats[0], 0
    for c in cats:
        text = " ".join([c] + [s.name for s in master.skills if s.category == c])
        overlap = len(words & set(_loose(text).split()))
        if overlap > best_overlap:
            best, best_overlap = c, overlap
    return best


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")


def trim_summary(text: str, matcher: Matcher, max_chars: int) -> str:
    """Keep the opening sentence plus the sentences that best match the job.

    Whole sentences from the master only, in their original order, within max_chars.
    Nothing is reworded. max_chars <= 0 keeps the summary as written.
    """
    text = " ".join(text.split())
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    sentences = _SENTENCE_END.split(text)
    keep = {0}
    used = len(sentences[0])
    ranked = sorted(range(1, len(sentences)), key=lambda i: (-matcher.text_score(sentences[i]), i))
    for i in ranked:
        if used + 1 + len(sentences[i]) <= max_chars:
            keep.add(i)
            used += 1 + len(sentences[i])
    return " ".join(sentences[i] for i in sorted(keep))


def select(master: MasterResume, matcher: Matcher, reviews: list[MissingSkill], *,
           settings: Settings | None = None, available_skills: list[Skill] | None = None,
           skill_relevance: dict[str, float] | None = None) -> Selection:
    sel = Selection()
    matcher.database_skills = available_skills or []
    bullet_scores = score_bullets(master, matcher, skill_relevance)
    sel.project_scores = score_projects(master, bullet_scores, matcher)
    skill_source = master.skills if available_skills is None else available_skills
    scoring_master = master if available_skills is None else master.model_copy(update={"skills": skill_source})
    sel.skill_scores = score_skills(scoring_master, matcher)

    # Roles: date order, bullets by score (ties keep master order).
    for role in master.roles:
        sel.role_ids.append(role.source_id)
        ranked = sorted(role.bullets, key=lambda b: (-bullet_scores[b.source_id], -impact_score(b.text)))
        policy = settings.role_policy(role.title, role.company) if settings else None
        maximum = policy.max_bullets if policy else None
        for index, b in enumerate(ranked):
            if maximum is not None and index >= maximum:
                sel.policy_dropped_ids.append(b.source_id)
            sel.bullets.append(TailoredBullet(
                source_id=b.source_id, parent_id=role.source_id, original_text=b.text,
                final_text=b.text, status=BulletStatus.original, score=round(bullet_scores[b.source_id], 3),
                impact_score=impact_score(b.text)))

    # Projects by score; bullets inside by score.
    for proj in sorted(master.projects, key=lambda p: -sel.project_scores[p.source_id]):
        sel.project_ids.append(proj.source_id)
        for b in sorted(proj.bullets, key=lambda b: -bullet_scores[b.source_id]):
            sel.bullets.append(TailoredBullet(
                source_id=b.source_id, parent_id=proj.source_id, original_text=b.text,
                final_text=b.text, score=round(bullet_scores[b.source_id], 3),
                impact_score=impact_score(b.text)))

    for edu in master.education:
        sel.education_ids.append(edu.source_id)
        for d in edu.details:
            sel.bullets.append(TailoredBullet(
                source_id=d.source_id, parent_id=edu.source_id, original_text=d.text,
                final_text=d.text, score=round(bullet_scores[d.source_id], 3)))
    if master.summary:
        limit = settings.summary_max_chars if settings else 0
        short = trim_summary(master.summary.text, matcher, limit)
        sel.bullets.append(TailoredBullet(
            source_id=master.summary.source_id, parent_id="summary",
            original_text=master.summary.text, final_text=short,
            status=BulletStatus.original if short == master.summary.text else BulletStatus.edited))

    sel.certification_ids = [c.source_id for c in master.certifications]

    # Skills: dedupe by name, order inside each line by score.
    seen: set[str] = set()
    kept = []
    for s in skill_source:
        key = _loose(s.name)
        if key in seen:
            continue
        seen.add(key)
        kept.append(s)
    order_in_master = {s.source_id: i for i, s in enumerate(skill_source)}
    kept.sort(key=lambda s: (-sel.skill_scores[s.source_id], order_in_master[s.source_id]))
    by_cat: dict[str, list[str]] = {}
    for s in kept:
        by_cat.setdefault(s.category, []).append(s.source_id)

    approved = [r for r in reviews if r.decision == Decision.approved and r.kind != "certification"]
    for r in approved:
        r.category = r.category or place_approved(r, master)

    def cat_score(c: str) -> float:
        best = max((sel.skill_scores[sid] for sid in by_cat.get(c, [])), default=0.0)
        return best + sum(0.5 for r in approved if r.category == c)

    category_source = list(dict.fromkeys([*master.order.skill_categories, *(s.category for s in skill_source)]))
    cats = [c for c in category_source if c in by_cat or any(r.category == c for r in approved)]
    pinned = [c for c in cats if c in master.order.pinned_last]
    free = [c for c in cats if c not in pinned]
    master_pos = {c: i for i, c in enumerate(category_source)}
    free.sort(key=lambda c: (-cat_score(c), master_pos[c]))
    sel.skill_category_order = free + pinned
    sel.skill_ids = [sid for c in sel.skill_category_order for sid in by_cat.get(c, [])]

    # Terms worth bolding, most relevant first: master skill names that match the JD,
    # then approved items.
    ranked: list[str] = []
    for r in sorted(matcher.requirements, key=lambda r: -r.weight):
        for s in skill_source:
            if matcher.matches_skill(r, s):
                for name in [s.name] + s.aliases:
                    if matcher.in_text(r, name) or _loose(name) == _loose(r.term):
                        if name not in ranked:
                            ranked.append(name)
    ranked += [r.term for r in approved if r.term not in ranked]
    sel.ranked_terms = ranked
    return sel


def orphan_issues(master: MasterResume, skill_ids: list[str], reviews: list[MissingSkill],
                  extra_terms: list[str], database_skills: list[Skill] | None = None) -> list[Issue]:
    """Every skill shown must be a master skill, eligible database skill, or legacy approval."""
    issues: list[Issue] = []
    master_ids = {s.source_id for s in [*master.skills, *(database_skills or [])]}
    approved = {r.term.lower() for r in reviews if r.decision == Decision.approved}
    for sid in skill_ids:
        if sid not in master_ids:
            issues.append(Issue(code="orphan_skill", message=f'Skill id "{sid}" is not in the master resume.'))
    for term in extra_terms:
        if term.lower() not in approved:
            issues.append(Issue(code="orphan_skill", message=f'"{term}" is listed but was never approved.'))
    return issues
