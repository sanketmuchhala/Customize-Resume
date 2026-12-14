"""Explainable skill, job-match, and bullet relevance scoring."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date

from tailor.config import Settings
from tailor.db.skills import SkillView, normalize_skill
from tailor.models import (
    FitResult,
    HardFlag,
    JobRequirements,
    MasterResume,
    MatchBreakdown,
    ScoreComponent,
    Skill,
    SkillScore,
)
from tailor.pipeline.match import impact_score

PROFICIENCY = {None: 0.25, "learning": 0.45, "working": 0.75, "strong": 1.0}
EVIDENCE = {"job": 1.0, "project": 0.8, "lab": 0.65, "cert": 0.55, "coursework": 0.45}
SENIORITY_YEARS = {"intern": 0, "junior": 1, "mid": 3, "senior": 5, "lead": 7, "manager": 7}
MONTHS = {name.lower(): index for index, name in enumerate(calendar.month_name) if name}
MONTHS.update({name.lower(): index for index, name in enumerate(calendar.month_abbr) if name})


@dataclass
class EngineResult:
    fit: FitResult
    skill_relevance: dict[str, float]


def _skill(record: SkillView) -> Skill:
    return Skill(source_id=f"db.{record.id}", name=record.name, category=record.category,
                 aliases=[record.canonical_name, *record.aliases],
                 evidence=[item.source_id for item in record.evidence])


def _years_months(master: MasterResume, as_of: date) -> set[tuple[int, int]]:
    occupied: set[tuple[int, int]] = set()
    for role in master.roles:
        text = (role.dates or "").lower()
        hits = list(re.finditer(rf"\b({'|'.join(MONTHS)})\.?\s+(20\d{{2}}|19\d{{2}})\b|\b(20\d{{2}}|19\d{{2}})\b", text))
        if not hits:
            continue
        start = end = None
        for hit in hits:
            if hit.group(1):
                month, year = MONTHS[hit.group(1)], int(hit.group(2))
            else:
                month, year = 1, int(hit.group(3))
            if start is None:
                start = (year, month)
            end = (year, month)
        if start is None:
            continue
        if "present" in text or "current" in text:
            end = (as_of.year, as_of.month)
        if end is None:
            end = start
        for year in range(start[0], end[0] + 1):
            first = start[1] if year == start[0] else 1
            last = end[1] if year == end[0] else 12
            for month in range(first, last + 1):
                occupied.add((year, month))
    return occupied


def candidate_years(master: MasterResume, as_of: date) -> float:
    return round(len(_years_months(master, as_of)) / 12, 2)


class RelevanceEngine:
    def __init__(self, settings: Settings, demand: dict[str, int], as_of: date):
        self.settings = settings
        self.demand = demand
        self.as_of = as_of

    def score_skill(self, record: SkillView) -> SkillScore:
        if record.last_used:
            age = max(0.0, (self.as_of - record.last_used).days / 365.25)
            recency = max(0.0, 1.0 - age / 5.0)
        else:
            recency = 0.35
        proficiency = PROFICIENCY[record.proficiency]
        strengths = [EVIDENCE[item.context] for item in record.evidence]
        evidence = min(1.0, max(strengths, default=0.0) + max(0, len(strengths) - 1) * 0.05)
        terms = [record.name, record.canonical_name, *record.aliases]
        uses = max((self.demand.get(normalize_skill(term), 0) for term in terms), default=0)
        peak = max(self.demand.values(), default=0)
        demand = uses / peak if peak else 0.0
        weights = self.settings.skill_weights
        overall = 100 * (
            weights["recency"] * recency + weights["proficiency"] * proficiency
            + weights["evidence"] * evidence + weights["demand"] * demand)
        reason = (f"recency {recency:.2f}, proficiency {proficiency:.2f}, evidence {evidence:.2f}, "
                  f"demand {demand:.2f} across {uses} saved JD(s)")
        return SkillScore(source_id=f"db.{record.id}", name=record.name, overall=round(overall, 2),
                          recency=round(recency, 4), proficiency=round(proficiency, 4),
                          evidence=round(evidence, 4), demand=round(demand, 4), reason=reason)

    def score_skills(self, records: list[SkillView]) -> list[SkillScore]:
        return sorted((self.score_skill(record) for record in records), key=lambda score: -score.overall)

    @staticmethod
    def _coverage(terms: list[str], records: list[SkillView], matcher) -> tuple[float, list[str], list[str]]:
        if not terms:
            return 1.0, [], []
        matched, missing = [], []
        for term in terms:
            requirement = next((r for r in matcher.requirements if r.term == term), None)
            hit = requirement is not None and any(matcher.matches_skill(requirement, _skill(record)) for record in records)
            (matched if hit else missing).append(term)
        return len(matched) / len(terms), matched, missing

    def job_match(self, master: MasterResume, matcher, records: list[SkillView],
                  requirements: JobRequirements) -> EngineResult:
        skill_scores = self.score_skills(records)
        by_name = {score.name: score for score in skill_scores}
        matched_records: dict[str, SkillView] = {}
        for requirement in matcher.requirements:
            record = next((r for r in records if matcher.matches_skill(requirement, _skill(r))), None)
            if record is not None:
                matched_records[record.name] = record

        required_terms = [*requirements.skills, *requirements.frameworks]
        required, matched_required, missing_required = self._coverage(required_terms, records, matcher)
        preferred, matched_preferred, missing_preferred = self._coverage(requirements.preferred_skills, records, matcher)
        tools, matched_tools, missing_tools = self._coverage(requirements.tools, records, matcher)

        matched_scores = sorted((by_name[name] for name in matched_records), key=lambda score: -score.overall)
        evidence = sum(score.evidence for score in matched_scores) / len(matched_scores) if matched_scores else 0.0
        recency = sum(score.recency for score in matched_scores) / len(matched_scores) if matched_scores else 0.0
        years = candidate_years(master, self.as_of)
        expected_years = requirements.years_required
        seniority_years = SENIORITY_YEARS.get(requirements.seniority)
        target_years = expected_years if expected_years is not None else seniority_years
        experience = min(1.0, years / target_years) if target_years else 0.75
        education_text = " ".join(f"{e.degree} {e.institution}" for e in master.education).casefold()
        education = 1.0 if not requirements.education_required else float(
            requirements.education_required.casefold() in education_text)
        cert_text = " ".join(f"{c.name} {c.issuer or ''}" for c in master.certifications)
        cert_hits = [term for term in requirements.certifications if any(r.term == term and matcher.in_text(r, cert_text)
                                                                         for r in matcher.requirements)]
        certifications = len(cert_hits) / len(requirements.certifications) if requirements.certifications else 1.0
        if requirements.industry == "unknown":
            domain = 0.5
        else:
            master_text = " ".join([*(b.text for b in master.all_bullets().values()),
                                    *(r.title for r in master.roles), *(p.name for p in master.projects)]).casefold()
            domain = float(requirements.industry.casefold() in master_text)

        flags: list[HardFlag] = []
        if requirements.clearance_required:
            flags.append(HardFlag(code="clearance", message="Security clearance is required."))
        if requirements.citizenship_required:
            flags.append(HardFlag(code="citizenship", message="US citizenship is required."))
        if expected_years is not None and expected_years > years + 2:
            flags.append(HardFlag(code="years", message=f"Requires {expected_years:g} years; master shows {years:g}."))
        if requirements.remote_policy in {"onsite", "hybrid"}:
            flags.append(HardFlag(
                code="location", message=f"{requirements.remote_policy.title()} work"
                f"{f' in {requirements.location}' if requirements.location else ''}; verify the location rule."))

        values = {
            "required": required, "preferred": preferred, "evidence": evidence, "recency": recency,
            "experience": experience, "education": education, "certifications": certifications,
            "domain": domain, "tools": tools,
        }
        reasons = {
            "required": f"{len(matched_required)}/{len(required_terms)} required skills and frameworks covered",
            "preferred": f"{len(matched_preferred)}/{len(requirements.preferred_skills)} preferred skills covered",
            "evidence": "Average evidence strength across matched database skills",
            "recency": "Average recency across matched database skills",
            "experience": f"{years:g} years from master roles; target {target_years if target_years is not None else 'not stated'}",
            "education": "Degree requirement checked against master education",
            "certifications": f"{len(cert_hits)}/{len(requirements.certifications)} requested certifications matched",
            "domain": "Industry evidence checked against master content",
            "tools": f"{len(matched_tools)}/{len(requirements.tools)} requested tools covered",
        }
        labels = {
            "required": "Required skills", "preferred": "Preferred skills", "evidence": "Evidence strength",
            "recency": "Skill recency", "experience": "Experience", "education": "Education",
            "certifications": "Certifications", "domain": "Domain", "tools": "Tools",
        }
        components = []
        for key, weight in self.settings.job_weights.items():
            value = max(0.0, min(1.0, values[key]))
            components.append(ScoreComponent(key=key, label=labels[key], weight=weight, value=round(value, 4),
                                             points=round(100 * weight * value, 2), reason=reasons[key]))
        overall = round(sum(component.points for component in components), 1)

        matched = [*matched_required, *matched_preferred, *matched_tools, *cert_hits]
        missing = [*missing_required, *missing_preferred, *missing_tools]
        missing.extend(term for term in requirements.certifications if term not in cert_hits)
        keyword_hits = [r.term for r in matcher.requirements if r.kind == "keyword" and matcher.in_text(
            r, " ".join(b.text for b in master.all_bullets().values()))]
        matched.extend(keyword_hits)
        missing.extend(r.term for r in matcher.requirements if r.kind == "keyword" and r.term not in keyword_hits)
        all_terms = requirements.all_terms()
        matched_unique = list(dict.fromkeys(matched))
        coverage = round(len(matched_unique) / len(all_terms), 3) if all_terms else 0.0

        strengths = [f"{score.name}: {score.overall:.0f}/100 ({score.reason})" for score in matched_scores[:5]]
        gaps = [f"{term}: not backed by an eligible Skills database record"
                for term in dict.fromkeys(missing)]
        weak = sorted(components, key=lambda component: component.value)
        for component in weak:
            if len(strengths) < 5 and component.value >= 0.75:
                strengths.append(f"{component.label}: {component.reason}")
            if len(gaps) < 5 and component.value < 0.75:
                gaps.append(f"{component.label}: {component.reason}")
        strengths, gaps = strengths[:5], gaps[:5]
        if overall >= 80:
            verdict = "strong fit"
        elif overall >= 65:
            verdict = "worth applying"
        elif overall >= 45:
            verdict = "stretch"
        else:
            verdict = "not a fit"
        reason = f"{overall:.1f}/100. {strengths[0] if strengths else 'No major strengths identified.'}"
        if gaps:
            reason += f" Main gap: {gaps[0]}."
        breakdown = MatchBreakdown(overall=overall, components=components, strengths=strengths, gaps=gaps,
                                   flags=flags, verdict=verdict, reason=reason, skills=skill_scores)
        fit = FitResult(score=overall, matched=list(dict.fromkeys(matched)), missing=list(dict.fromkeys(missing)),
                        coverage=coverage, breakdown=breakdown)
        return EngineResult(fit=fit, skill_relevance={score.source_id: score.overall for score in skill_scores})


def bullet_relevance(master: MasterResume, matcher, skill_relevance: dict[str, float] | None = None) -> dict[str, float]:
    total = max(0.001, sum(requirement.weight for requirement in matcher.requirements))
    scores: dict[str, float] = {}
    role_count = max(1, len(master.roles))
    database_skills = getattr(matcher, "database_skills", [])

    def database_component(text: str) -> float:
        hits = [skill_relevance.get(skill.source_id, 0.0) / 100 for skill in database_skills
                if any(re.search(rf"(?<![\w]){re.escape(name)}(?![\w])", text, re.IGNORECASE)
                       for name in [skill.name, *skill.aliases])]
        return sum(hits) / len(hits) if hits else 0.0

    for index, role in enumerate(master.roles):
        role_recency = 1.0 - index / role_count
        for bullet in role.bullets:
            text_component = matcher.text_score(bullet.text) / total
            if skill_relevance:
                scores[bullet.source_id] = 100 * (
                    0.55 * text_component + 0.25 * database_component(bullet.text)
                    + 0.10 * impact_score(bullet.text) + 0.10 * role_recency)
            else:
                scores[bullet.source_id] = 100 * (
                    0.75 * text_component + 0.15 * impact_score(bullet.text) + 0.10 * role_recency)
    for project in master.projects:
        header = matcher.text_score(project.name) / total
        for bullet in project.bullets:
            scores[bullet.source_id] = 100 * (
                0.65 * (matcher.text_score(bullet.text) / total) + 0.20 * header
                + 0.15 * impact_score(bullet.text))
    for education in master.education:
        for detail in education.details:
            scores[detail.source_id] = 100 * 0.85 * matcher.text_score(detail.text) / total
    if master.summary:
        scores[master.summary.source_id] = 100 * 0.85 * matcher.text_score(master.summary.text) / total
    return scores
