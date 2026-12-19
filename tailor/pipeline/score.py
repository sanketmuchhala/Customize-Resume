"""Job match score, hard flags and verdict. Plain code, no LLM.

How much a skill counts ("strength", 0 to 1):

    proficiency x evidence x recency (+0.05 per extra piece of evidence, at most +0.10)

- proficiency: the level you set on the Skills page (not set counts as "").
- evidence: the strongest kind of proof (a job bullet beats a project, a project
  beats coursework, being only on your skills line counts least).
- recency: halves every half_life_years since you last used it (the date you set,
  else the end of the latest role whose bullets prove it), never below recency_floor.

Each JD term takes the best strength any proof of it has: a Skills-page skill, a
master skills-line skill, a bullet (job bullets carry their role's recency), or
other master text such as a certification. Its credit is then

    shown_floor + (1 - shown_floor) x strength

so being shown at all matters most and how well it is proven refines it. A term
with no proof earns 0.

The score (0 to 100) is a weighted sum of parts; weights are in [scoring.weights]:

- required:   credit over the required terms, each weighted by kind (keywords half)
- preferred:  the same over preferred terms
- experience: your years (internships weighted) over the years asked, capped at 1
- education:  1 if your highest degree meets the minimum, less if not

A part the JD gives no data for is left out and the others re-weighted.
Hard requirements (clearance, citizenship, work setup, location, years, degree)
are flags beside the score, not inside it. A failed flag makes the verdict
"Long shot" whatever the score. Demand (how many of your saved JDs ask for a
term) only changes the order of strengths and gaps, never the score.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from tailor.config import Scoring
from tailor.models import Flag, JobRequirements, MasterResume, MatchPart, MatchScore, TermNote
from tailor.pipeline.dates import end_of, is_internship, months_of_experience, recency, years_since
from tailor.pipeline.match import KIND_WEIGHTS, Matcher, Requirement, role_recency
from tailor.pipeline.placement import KnownSkill, _names_term
from tailor.profile import Profile

DEGREES = {"none": 0, "associate": 1, "bachelor": 2, "master": 3, "phd": 4}
_DEGREE_NAMES = {1: "an associate degree", 2: "a bachelor's", 3: "a master's", 4: "a PhD"}
# An abbreviation may end with a dot ("B.E.", "B.Tech.", "M.S."): "(?:\.|\b)" accepts either.
_END = r"(?:\.|\b)"
_DEGREE_RES = [
    (4, rf"\bph\.?\s?d{_END}|doctor(ate)? of"),
    (3, rf"\bmaster|\bm\.?\s?s\.?c?{_END}|\bmba\b|\bm\.?\s?tech{_END}|\bm\.?\s?eng{_END}|\bm\.?\s?a{_END}"),
    (2, rf"\bbachelor|\bb\.?\s?s\.?c?{_END}|\bb\.?\s?a{_END}|\bb\.?\s?e{_END}|\bb\.?\s?tech{_END}|\bb\.?\s?eng{_END}"),
    (1, r"\bassociate"),
]
# Requirements no amount of skill offsets: a fail here makes the verdict the lowest one.
DEAL_BREAKERS = {"clearance", "citizenship", "work_setup"}
_CLEARANCES = [(4, r"ts\s*/\s*sci|ts\s+sci|sci\b"), (3, r"top\s+secret|\bts\b"), (2, r"\bsecret\b"),
               (1, r"public\s+trust")]


def degree_level(text: str) -> int | None:
    for level, rx in _DEGREE_RES:
        if re.search(rx, text, re.IGNORECASE):
            return level
    return None


def clearance_level(text: str | None) -> int | None:
    if not text:
        return None
    for level, rx in _CLEARANCES:
        if re.search(rx, text, re.IGNORECASE):
            return level
    return None


def education_level(entry) -> int | None:
    """Degree level of an education entry. Reads the degree field, and the institution
    field when the degree field names no degree: an import can swap the two lines
    (school first, degree second), and the degree must still count."""
    level = degree_level(entry.degree or "")
    return level if level is not None else degree_level(entry.institution or "")


def years_of_experience(master: MasterResume, intern_weight: float, today: date | None = None) -> float:
    roles = [(r.dates, intern_weight if is_internship(r.title) else 1.0) for r in master.roles]
    return round(months_of_experience(roles, today) / 12, 1)


def _fmt_years(y: float) -> str:
    return f"{y:g} year{'s' if y != 1 else ''}"


@dataclass
class Credit:
    value: float = 0.0
    note: str = ""


@dataclass
class Engine:
    master: MasterResume
    matcher: Matcher
    known: list[KnownSkill] | tuple[KnownSkill, ...] = ()
    scoring: Scoring = field(default_factory=Scoring)
    today: date | None = None

    def __post_init__(self) -> None:
        self.prof = dict(self.scoring.proficiency)
        self.ev = dict(self.scoring.evidence)
        self.role_rec = role_recency(self.master, self.scoring)
        self.role_of: dict[str, str] = {}
        for role in self.master.roles:
            self.role_of[role.source_id] = role.source_id
            for b in role.bullets:
                self.role_of[b.source_id] = role.source_id
        self.roles = {r.source_id: r for r in self.master.roles}
        self.project_kind: dict[str, str] = {}
        for p in self.master.projects:
            kind = "lab" if p.inline or re.search(r"\blabs?\b|cyber range|home lab", p.name, re.I) else "project"
            self.project_kind[p.source_id] = kind
            for b in p.bullets:
                self.project_kind[b.source_id] = kind
        self.cert_ids = {c.source_id for c in self.master.certifications}
        self.edu_ids = {e.source_id for e in self.master.education} | {
            d.source_id for e in self.master.education for d in e.details}

    def _recency(self, years_ago: float | None) -> float:
        s = self.scoring
        return recency(years_ago, s.half_life_years, s.recency_floor, s.undated)

    def _evidence_kind(self, source_id: str) -> str:
        if source_id in self.role_of:
            return "job"
        if source_id in self.project_kind:
            return self.project_kind[source_id]
        if source_id in self.cert_ids:
            return "cert"
        if source_id in self.edu_ids:
            return "coursework"
        return "skills_line"

    def strength(self, k: KnownSkill) -> Credit:
        """How much a Skills-page skill counts, 0 to 1."""
        kinds = [self._evidence_kind(e) for e in k.evidence_ids] or ["skills_line"]
        best_kind = max(kinds, key=lambda kd: self.ev.get(kd, 0.0))
        if k.last_used:
            m = re.match(r"(\d{4})(?:-(\d{2}))?", k.last_used)
            ago = years_since((int(m.group(1)), int(m.group(2) or 12)), self.today) if m else None
            when = f"last used {k.last_used}"
        else:
            roles = [self.roles[self.role_of[e]] for e in k.evidence_ids if e in self.role_of]
            ends = [x for x in (end_of(r.dates, self.today) for r in roles) if x]
            ago = years_since(max(ends), self.today) if ends else None
            when = f"latest at {roles[0].title}" if roles else ""
        value = self.prof.get(k.proficiency or "", self.prof.get("", 0.9)) * self.ev.get(best_kind, 0.7) \
            * self._recency(ago) + min(0.10, 0.05 * max(0, len(k.evidence_ids) - 1))
        n = len(k.evidence_ids)
        proof = f"shown by {n} item{'s' if n != 1 else ''}" if n else (
            "on your skills line" if k.on_master else f"rated {k.proficiency}")
        bits = [proof] + ([f"rated {k.proficiency}"] if k.proficiency and n else []) + ([when] if when else [])
        return Credit(min(1.0, value), "; ".join(bits))

    def credit(self, r: Requirement) -> Credit:
        """The best credit any proof of this JD term earns."""
        best = Credit()

        def offer(value: float, note: str) -> None:
            nonlocal best
            if value > best.value:
                best = Credit(min(1.0, value), note)

        by_master = {k.master_id: k for k in self.known if k.master_id}
        for k in self.known:
            if (k.proven or k.on_master) and _names_term(r, k, self.matcher):
                c = self.strength(k)
                offer(c.value, f"{k.name}: {c.note}")
        base = self.prof.get("", 0.9)
        for s in self.master.skills:
            if self.matcher.matches_skill(r, s):
                k = by_master.get(s.source_id)
                if k is not None:
                    c = self.strength(k)
                    offer(c.value, f"{s.name}: {c.note}")
                else:
                    offer(base * self.ev.get("skills_line", 0.7) * self.scoring.undated,
                          f"{s.name}: on your skills line")
        for role in self.master.roles:
            hits = [b for b in role.bullets if self.matcher.in_text(r, b.text)]
            if hits:
                rec = self.role_rec[role.source_id]
                offer(base * self.ev.get("job", 1.0) * rec + min(0.10, 0.05 * (len(hits) - 1)),
                      f"in {len(hits)} bullet{'s' if len(hits) != 1 else ''} at {role.title}")
        for p in self.master.projects:
            if self.matcher.in_text(r, p.name) or any(self.matcher.in_text(r, b.text) for b in p.bullets):
                kind = self.project_kind[p.source_id]
                offer(base * self.ev.get(kind, 0.9) * self.scoring.undated, f"in your {kind} {p.name}")
        for c in self.master.certifications:
            if self.matcher.in_text(r, f"{c.name} {c.issuer or ''}"):
                offer(base * self.ev.get("cert", 0.85), f"certification: {c.name}")
        for e in self.master.education:
            texts = [e.degree, e.institution] + [d.text for d in e.details]
            if any(self.matcher.in_text(r, t) for t in texts):
                offer(base * self.ev.get("coursework", 0.75), f"in your education at {e.institution}")
        if best.value == 0 and any(self.matcher.in_text(r, c) for c in self.master.order.skill_categories):
            offer(0.5 * base * self.ev.get("skills_line", 0.7), "a skills line heading names it")
        return best


def years_credit(years: float, need: float, grace: float) -> float:
    """Years asked are a guide: grace x need or more is full credit, less falls in proportion."""
    return 1.0 if not need else min(1.0, years / (need * grace))


def _flags(req: JobRequirements, profile: Profile, years: float, degree: int | None,
           grace: float = 0.75) -> list[Flag]:
    flags: list[Flag] = []
    if req.years_required:
        need = req.years_required
        if years >= need:
            flags.append(Flag(code="years", label="Experience", status="ok",
                              detail=f"{_fmt_years(years)} against {_fmt_years(need)} asked."))
        elif years >= grace * need:
            flags.append(Flag(code="years", label="Experience", status="ok",
                              detail=f"{_fmt_years(years)} against {_fmt_years(need)} asked: close enough. "
                                     "Years in a posting are a guide, not a cutoff."))
        else:
            short = round(need - years, 1)
            flags.append(Flag(code="years", label="Experience", status="warn" if years >= 0.5 * need else "fail",
                              detail=f"{_fmt_years(years)} against {_fmt_years(need)} asked "
                                     f"({_fmt_years(short)} short; internships count half)."))
    need_deg = DEGREES.get(req.education, 0)
    if need_deg:
        name = _DEGREE_NAMES[need_deg]
        if degree is not None and degree >= need_deg:
            flags.append(Flag(code="education", label="Degree", status="ok", detail=f"Asks for {name}; you have it."))
        elif req.education_equivalent:
            flags.append(Flag(code="education", label="Degree", status="warn",
                              detail=f"Asks for {name} or equivalent experience."))
        else:
            flags.append(Flag(code="education", label="Degree", status="fail",
                              detail=f"Asks for {name}; your master resume does not show one."))
    if req.clearance:
        need_c, have_c = clearance_level(req.clearance), clearance_level(profile.clearance)
        if have_c is not None and need_c is not None and have_c >= need_c:
            flags.append(Flag(code="clearance", label="Clearance", status="ok",
                              detail=f"Asks for {req.clearance}; you hold {profile.clearance}."))
        elif have_c is None and not profile.has_no_clearance:
            flags.append(Flag(code="clearance", label="Clearance", status="check",
                              detail=f"Asks for {req.clearance} clearance. Set yours in Your details."))
        else:
            flags.append(Flag(code="clearance", label="Clearance", status="fail",
                              detail=f"Asks for {req.clearance}; you hold "
                                     f"{profile.clearance or 'no clearance'}."))
    if req.citizenship:
        status = "check" if profile.us_citizen is None else ("ok" if profile.us_citizen else "fail")
        flags.append(Flag(code="citizenship", label="Citizenship", status=status,
                          detail="Requires US citizenship." + (" Set yours in Your details." if status == "check"
                                                               else "")))
    if req.work_setup != "unknown":
        where = f" in {req.location}" if req.location else ""
        if not profile.work_setups:
            status, note = "check", " Set the setups you accept in Your details."
        elif req.work_setup in profile.work_setups:
            status, note = "ok", ""
        else:
            status, note = "fail", f" You accept {', '.join(profile.work_setups)}."
        flags.append(Flag(code="work_setup", label="Work setup", status=status,
                          detail=f"{req.work_setup.capitalize()}{where}.{note}"))
    if req.location and req.work_setup != "remote" and profile.locations:
        low = req.location.lower()
        ok = any(p.lower() in low or low in p.lower() for p in profile.locations)
        flags.append(Flag(code="location", label="Location", status="ok" if ok else "check",
                          detail=f"{req.location}." + ("" if ok else " Not one of the places in Your details.")))
    return flags


def score_match(master: MasterResume, req: JobRequirements, matcher: Matcher,
                known: list[KnownSkill] | tuple[KnownSkill, ...] = (), scoring: Scoring = Scoring(),
                profile: Profile | None = None, demand: dict[str, int] | None = None, jd_count: int = 0,
                today: date | None = None) -> MatchScore:
    profile = profile or Profile()
    demand = demand or {}
    engine = Engine(master, matcher, known, scoring, today)
    credits = {}
    for r in matcher.requirements:
        c = engine.credit(r)
        if c.value > 0:
            c.value = scoring.shown_floor + (1 - scoring.shown_floor) * c.value
        credits[r.term] = c

    def asked(r: Requirement) -> int:
        key = re.sub(r"[\s\-/]+", " ", (r.canonical or r.term).lower()).strip()
        return demand.get(key, 0)

    def coverage(reqs: list[Requirement]) -> tuple[float, str]:
        total = sum(KIND_WEIGHTS[r.kind] for r in reqs)
        got = sum(KIND_WEIGHTS[r.kind] * credits[r.term].value for r in reqs)
        shown = sum(1 for r in reqs if credits[r.term].value > 0)
        strong = sum(1 for r in reqs if credits[r.term].value >= 0.75)
        return (got / total if total else 0.0), f"{shown} of {len(reqs)} shown, {strong} strongly"

    years = years_of_experience(master, scoring.intern_weight, today)
    degrees = [lv for e in master.education if (lv := education_level(e)) is not None]
    degree = max(degrees) if degrees else None

    parts: list[tuple[str, str, float, str]] = []
    required = [r for r in matcher.requirements if r.required]
    preferred = [r for r in matcher.requirements if not r.required]
    if required:
        parts.append(("required", "Required skills", *coverage(required)))
    if preferred:
        parts.append(("preferred", "Preferred skills", *coverage(preferred)))
    if req.years_required:
        parts.append(("experience", "Experience", years_credit(years, req.years_required, scoring.years_grace),
                      f"{_fmt_years(years)} of {_fmt_years(req.years_required)} asked"))
    need_deg = DEGREES.get(req.education, 0)
    if need_deg:
        if degree is not None and degree >= need_deg:
            edu, note = 1.0, f"{_DEGREE_NAMES[need_deg]} asked; you have it"
        else:
            edu = 0.6 if req.education_equivalent or (degree or 0) == need_deg - 1 else 0.2
            note = f"{_DEGREE_NAMES[need_deg]} asked"
            if req.education_equivalent:
                note += " or equivalent experience"
        parts.append(("education", "Education", edu, note))

    total_w = sum(scoring.weight_of(k) for k, *_ in parts)
    out_parts = [MatchPart(key=k, label=label, score=round(v, 3),
                           weight=round(scoring.weight_of(k) / total_w, 3) if total_w else 0.0, detail=d)
                 for k, label, v, d in parts]
    score = round(100 * sum(p.score * p.weight for p in out_parts), 1)

    def rank(r: Requirement) -> float:
        share = asked(r) / jd_count if jd_count else 0.0
        return KIND_WEIGHTS[r.kind] * (1 + scoring.demand_boost * share)

    def note_demand(r: Requirement) -> str:
        n = asked(r)
        return f"; asked for in {n} of your {jd_count} saved job descriptions" if jd_count > 1 and n > 1 else ""

    kind_name = {"skills": "skill", "tools": "tool", "frameworks": "framework",
                 "certifications": "certification", "keywords": "keyword"}
    hits = sorted((r for r in matcher.requirements if credits[r.term].value > 0),
                  key=lambda r: (not r.required, -credits[r.term].value * rank(r)))
    misses = sorted((r for r in matcher.requirements if credits[r.term].value == 0),
                    key=lambda r: (not r.required, -rank(r)))
    strengths = [TermNote(term=r.term, kind=kind_name[r.kind], required=r.required,
                          credit=round(credits[r.term].value, 2), note=credits[r.term].note + note_demand(r))
                 for r in hits[:5]]
    gaps = [TermNote(term=r.term, kind=kind_name[r.kind], required=r.required, credit=0.0,
                     note=("Required" if r.required else "Preferred") + note_demand(r))
            for r in misses[:5]]

    flags = _flags(req, profile, years, degree, scoring.years_grace)
    failed = [f for f in flags if f.status == "fail"]
    verdict = next((name for name, floor in scoring.verdicts if score >= floor), scoring.verdicts[-1][0])
    # Years and degree are weighted parts of the score, as employers weigh them; they
    # never force the verdict. Deal-breakers no score can offset still do.
    if any(f.code in DEAL_BREAKERS for f in failed):
        verdict = scoring.verdicts[-1][0]
    reason_bits = []
    for f in failed:
        first = f.detail.split(". ")[0].rstrip(".")
        reason_bits.append(f"{f.label.lower()} not met ({first[:1].lower() + first[1:]})")
    if required:
        shown = sum(1 for r in required if credits[r.term].value > 0)
        reason_bits.append(f"your resume shows {shown} of {len(required)} required terms")
    years_flag = next((f for f in flags if f.code == "years"), None)
    if years_flag is not None and years_flag.status != "ok":  # only mention years when they fall short
        reason_bits.append(f"{_fmt_years(years)} of experience against {_fmt_years(req.years_required)} asked")
    checks = [f.label.lower() for f in flags if f.status == "check"]
    if checks:
        reason_bits.append("check " + " and ".join(checks))
    reason = "; ".join(reason_bits) or "the job description lists no requirements to compare"
    return MatchScore(score=score, verdict=verdict, reason=reason[:1].upper() + reason[1:] + ".",
                      parts=out_parts, strengths=strengths, gaps=gaps, flags=flags, years=years)
