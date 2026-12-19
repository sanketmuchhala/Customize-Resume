"""Step 2: score master content against the JD requirements. Plain code, no LLM.

Bullet relevance and the job match score (score.py) share one engine: the same
requirement weights (kind, required or preferred) and the same recency decay.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from tailor.config import Scoring
from tailor.models import FitResult, JobRequirements, MasterResume, Skill
from tailor.pipeline.dates import end_of, recency, years_since
from tailor.validate.lexicon import Lexicon, find_spans
from tailor.validate.lint import _stem

# How much each kind of requirement counts toward the fit score.
KIND_WEIGHTS = {"skills": 1.0, "tools": 1.0, "frameworks": 1.0, "certifications": 1.0, "keywords": 0.5}
RECENCY_BOOST = 0.3  # added to a current role's bullets, decaying with how long ago the role ended
# Impact breaks ties between equally relevant bullets: a stated number or outcome wins.
IMPACT_WEIGHT = 0.15
_NUMBER_RE = re.compile(r"\d")
_OUTCOME_RE = re.compile(
    r"\b(reduc\w*|cut|improv\w*|increas\w*|sav\w*|lower\w*|decreas\w*|eliminat\w*|"
    r"prevent\w*|accelerat\w*|faster|resolv\w*|closed|remediat\w*)\b", re.IGNORECASE)


def impact(text: str) -> float:
    """0 to 1: does the bullet state a number or an outcome? Read from the text only."""
    return 0.6 * bool(_NUMBER_RE.search(text)) + 0.4 * bool(_OUTCOME_RE.search(text))


def _loose(text: str) -> str:
    return re.sub(r"[\s\-/]+", " ", text.lower()).strip()


# Trailing words a JD adds to a skill without changing it ("MLOps capabilities").
_GENERIC_TAIL = {"capabilities", "capability", "efforts", "activities", "experience", "knowledge", "concepts",
                 "skills"}
_PAREN = re.compile(r"\s*\(([^()]{1,40})\)")
_SLASH_GROUP = re.compile(r"[^\s/]+(?:/[^\s/]+)+")


def _initials_match(words: list[str], acronym: str) -> bool:
    caps = [c.lower() for c in acronym if c.isupper()]
    return len(caps) == len(words) and all(w[:1].lower() == c for w, c in zip(words, caps))


def _expand_parens(term: str) -> list[str]:
    """'Amazon Web Services (AWS)' -> the term without the parenthesis, and 'AWS'.
    'application programming interface (API) design' -> '... design' and 'API design'."""
    m = _PAREN.search(term)
    if not m:
        return [term]
    inner = m.group(1).strip()
    before, after = term[:m.start()], term[m.end():]
    out = _expand_parens((before + after).strip())
    if re.search(r"[A-Z]", inner) and " " not in inner:
        words = [w for w in re.split(r"[\s\-]+", before.strip()) if w]
        n = sum(c.isupper() for c in inner)
        keep = words[:-n] if 0 < n <= len(words) and _initials_match(words[-n:], inner) else []
        out += _expand_parens(" ".join([*keep, inner]) + after)
    return out


def _expand_slashes(term: str, depth: int = 0) -> list[str]:
    """'Docker/Kubernetes' -> both; 'tool/function calling' -> 'tool calling', 'function calling'.
    Pairs with a piece of two characters or fewer (CI/CD, TCP/IP, UI/UX, A/B) stay whole."""
    if depth > 3:
        return [term]
    for g in _SLASH_GROUP.finditer(term):
        pieces = g.group(0).split("/")
        if any(len(p.strip("()-,.")) <= 2 for p in pieces):
            continue
        before, after = term[:g.start()], term[g.end():]
        out = []
        for p in pieces:
            out += _expand_slashes(f"{before}{p}{after}".strip(), depth + 1)
            if after.strip() and re.search(r"[A-Z]", p):  # a name: "Claude/GPT models" -> "Claude"
                out += _expand_slashes(f"{before}{p}".strip(), depth + 1)
        return out
    return [term]


def term_alternatives(term: str) -> list[str]:
    """Names any of which shows a JD term: the term itself first, then its parts.

    JD terms often bundle options ("Docker/Kubernetes", "Terraform/CloudFormation") or a
    name with its acronym ("Amazon Web Services (AWS)"). A resume that shows one of the
    options, or uses the acronym, shows the term. Nothing here adds a fact: these are
    only the ways the JD itself named the term.
    """
    out: list[str] = []
    for a in _expand_parens(term.strip()):
        for b in _expand_slashes(a):
            words = b.split()
            if len(words) > 1 and words[-1].lower() in _GENERIC_TAIL:
                b2 = " ".join(words[:-1])
                out += [b, b2]
            else:
                out.append(b)
    seen, result = set(), []
    for a in [term.strip(), *out]:
        a = " ".join(a.split()).strip(" ,.-")
        if len(a) >= 2 and a.lower() not in seen:
            seen.add(a.lower())
            result.append(a)
    return result


_STOP = {"and", "or", "of", "the", "a", "an", "to", "for", "in", "with", "on", "at", "by", "&", "as"}


def _content_words(name: str) -> list[str]:
    words = [w.strip(",.;:()") for w in name.split()]
    return [w for w in words if w and w.lower() not in _STOP and w.lower() not in _GENERIC_TAIL]


def _word_present(word: str, raw: set[str], stems: set[str]) -> bool:
    parts = [p for p in word.split("-") if p]
    for p in parts:
        if len(p) <= 3 and any(c.isupper() for c in p):  # acronyms (API, PII, IAM) match exactly
            if p not in raw and p + "s" not in raw:  # "APIs" shows "API"
                return False
        elif _stem(p.lower()) not in stems:
            return False
    return True


def all_words_in(name: str, text: str) -> bool:
    """A 2- to 4-word JD phrase is shown by a line that uses every one of its words.

    JD phrases ("API design", "production real-time inference services") rarely appear
    word for word, but a line that names each part is evidence of it. Word forms match
    (model, modeling); short acronyms must match exactly; single words are not loosened.
    """
    words = _content_words(name)
    if not 2 <= len(words) <= 4:
        return False
    tokens = re.findall(r"[A-Za-z0-9+#]+", text)
    raw = set(tokens)
    stems = {_stem(t.lower()) for t in tokens}
    return all(_word_present(w, raw, stems) for w in words)


@dataclass
class Requirement:
    term: str
    kind: str
    weight: float  # kind weight, times preferred_factor for a preferred term
    canonical: str | None
    required: bool = True
    # Ways the JD named it (term_alternatives) and their lexicon canonicals, set by Matcher.
    alternatives: tuple[str, ...] = ()
    alt_canonicals: tuple[str, ...] = ()

    @property
    def names(self) -> tuple[str, ...]:
        return self.alternatives or (self.term,)


@dataclass
class Matcher:
    lexicon: Lexicon
    requirements: list[Requirement] = field(default_factory=list)

    @classmethod
    def from_requirements(cls, req: JobRequirements, lexicon: Lexicon,
                          preferred_factor: float = Scoring.preferred_factor) -> "Matcher":
        m = cls(lexicon)
        seen: set[str] = set()
        for kind, weight in KIND_WEIGHTS.items():
            for term in getattr(req, kind):
                canon = lexicon.canonical(term)
                key = canon or _loose(term)
                if key in seen:
                    continue
                seen.add(key)
                required = not req.is_preferred(term)
                alts = tuple(term_alternatives(term))
                canons = tuple(dict.fromkeys(c for a in alts if (c := lexicon.canonical(a))))
                m.requirements.append(Requirement(term, kind, weight * (1 if required else preferred_factor),
                                                  canon, required, alts, canons))
        return m

    # -- single checks --
    def in_text(self, r: Requirement, text: str, found: dict | None = None) -> bool:
        canons = r.alt_canonicals or ((r.canonical,) if r.canonical else ())
        if canons:
            found = found if found is not None else self.lexicon.find(text)
            if any(c in found for c in canons):
                return True
        if any(find_spans(text, name) for name in r.names):
            return True
        return any(all_words_in(name, text) for name in r.names)

    def shown_as(self, r: Requirement, text: str) -> str:
        """How this line shows the requirement, for the rewrite's focus terms: the JD's
        own wording that appears in the line, else its plainest alternative."""
        for name in r.names:
            if find_spans(text, name):
                return name
        found = self.lexicon.find(text)
        for c in r.alt_canonicals or ((r.canonical,) if r.canonical else ()):
            if c in found:
                start, end = found[c][0]
                return text[start:end]
        plain = [n for n in r.names if "/" not in n and "(" not in n]
        return min(plain, key=len) if plain else r.term

    def names_term(self, r: Requirement, name: str) -> bool:
        """Is this skill name one of the ways the JD named the requirement?"""
        if any(_loose(name) == _loose(n) for n in r.names):
            return True
        canon = self.lexicon.canonical(name)
        return bool(canon) and (canon == r.canonical or canon in r.alt_canonicals)

    def skill_names(self, skill: Skill) -> list[str]:
        return [skill.name] + skill.aliases

    def matches_skill(self, r: Requirement, skill: Skill) -> bool:
        for name in self.skill_names(skill):
            if self.names_term(r, name):
                return True
            if self.in_text(r, name):
                return True
        return False

    # -- scores --
    def text_hits(self, text: str) -> list[Requirement]:
        found = self.lexicon.find(text)
        return [r for r in self.requirements if self.in_text(r, text, found)]

    def text_score(self, text: str) -> float:
        return sum(r.weight for r in self.text_hits(text))

    def skill_score(self, skill: Skill) -> float:
        return sum(r.weight for r in self.requirements if self.matches_skill(r, skill))


def role_recency(master: MasterResume, scoring: Scoring = Scoring()) -> dict[str, float]:
    """0 to 1 per role, from how long ago it ended. Roles without readable dates fall back
    to their position (the master lists newest first)."""
    out: dict[str, float] = {}
    n = max(1, len(master.roles))
    for i, role in enumerate(master.roles):
        ago = years_since(end_of(role.dates))
        out[role.source_id] = (recency(ago, scoring.half_life_years, scoring.recency_floor, scoring.undated)
                               if ago is not None else 1 - i / n)
    return out


def score_bullets(master: MasterResume, matcher: Matcher, scoring: Scoring = Scoring()) -> dict[str, float]:
    """Relevance score for every bullet, keyed by source_id."""
    scores: dict[str, float] = {}
    rec = role_recency(master, scoring)
    for role in master.roles:
        boost = RECENCY_BOOST * rec[role.source_id]
        for b in role.bullets:
            scores[b.source_id] = matcher.text_score(b.text) + boost
    for proj in master.projects:
        header = matcher.text_score(proj.name)
        for b in proj.bullets:
            scores[b.source_id] = matcher.text_score(b.text) + 0.5 * header
    for edu in master.education:
        for d in edu.details:
            scores[d.source_id] = matcher.text_score(d.text)
    if master.summary:
        scores[master.summary.source_id] = matcher.text_score(master.summary.text)
    return scores


def score_projects(master: MasterResume, bullet_scores: dict[str, float], matcher: Matcher) -> dict[str, float]:
    out = {}
    for p in master.projects:
        own = matcher.text_score(p.name)
        best = max((bullet_scores.get(b.source_id, 0.0) for b in p.bullets), default=0.0)
        total = sum(bullet_scores.get(b.source_id, 0.0) for b in p.bullets)
        out[p.source_id] = own + best + 0.25 * total
    return out


def score_skills(master: MasterResume, matcher: Matcher) -> dict[str, float]:
    return {s.source_id: matcher.skill_score(s) + 0.05 * len(s.evidence) for s in master.skills}


def master_text_blocks(master: MasterResume) -> list[str]:
    """Every piece of master text a requirement could be found in."""
    blocks = [b.text for b in master.all_bullets().values()]
    blocks += [p.name for p in master.projects]
    blocks += [f"{c.name} {c.issuer or ''}" for c in master.certifications]
    blocks += [f"{e.degree} {e.institution}" for e in master.education]
    blocks += [r.title for r in master.roles]
    blocks += master.order.skill_categories  # your own labels, such as "Security Operations"
    return blocks


def fit(master: MasterResume, matcher: Matcher) -> FitResult:
    """Fit score: weighted share of JD requirements the master resume covers."""
    blocks = master_text_blocks(master)
    matched, missing = [], []
    got = total = 0.0
    for r in matcher.requirements:
        total += r.weight
        hit = any(matcher.matches_skill(r, s) for s in master.skills) or any(
            matcher.in_text(r, b) for b in blocks
        )
        if hit:
            got += r.weight
            matched.append(r.term)
        else:
            missing.append(r.term)
    n = len(matcher.requirements)
    return FitResult(
        score=round(100 * got / total, 1) if total else 0.0,
        matched=matched,
        missing=missing,
        coverage=round(len(matched) / n, 3) if n else 0.0,
    )
