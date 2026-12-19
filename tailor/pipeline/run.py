"""Runs the pipeline steps in order and builds the TailoredResume.

analyze()  JD -> requirements, fit, placed skills and gaps, first ordering
place()    place skills from the Skills database and score the match (again after any change)
rewrite()  place, reorder, rephrase bullets, validate, bold
"""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from tailor.config import Settings
from tailor.llm.base import CachedLLM
from tailor.models import (
    AuditReport,
    BulletStatus,
    MasterResume,
    TailoredResume,
)
from tailor.pipeline import extract
from tailor.pipeline import rewrite as rw
from tailor.pipeline.match import Matcher, fit
from tailor.pipeline.placement import KnownSkill, place_skills
from tailor.pipeline.score import score_match
from tailor.pipeline.select import orphan_issues, select
from tailor.profile import Profile


def master_hash(master: MasterResume) -> str:
    return hashlib.sha256(master.model_dump_json().encode("utf-8")).hexdigest()


def _apply_selection(t: TailoredResume, master: MasterResume, matcher: Matcher,
                     settings: Settings) -> list[str]:
    sel = select(master, matcher, t.placed_skills, settings.budget, settings.scoring)
    t.optional_ids = sel.optional_ids
    t.role_ids, t.project_ids = sel.role_ids, sel.project_ids
    t.education_ids, t.certification_ids = sel.education_ids, sel.certification_ids
    t.skill_ids, t.skill_category_order = sel.skill_ids, sel.skill_category_order
    t.bullets = sel.bullets
    return sel.ranked_terms


def skill_term_set(master: MasterResume, known, lexicon) -> set[str]:
    """Lowercased names of every master skill and proven Skills-page skill, with the terms inside them."""
    allowed: set[str] = set()

    def add(name: str) -> None:
        allowed.add(name.lower())
        if (c := lexicon.canonical(name)) is not None:
            allowed.add(c.lower())
        for term in lexicon.find(name):  # "SIEM (Splunk, Wazuh)" -> splunk, wazuh
            allowed.add(term.lower())
            allowed.update(n.lower() for n in lexicon.terms.get(term, []))

    for s in master.skills:
        for n in [s.name, *s.aliases]:
            add(n)
    for k in known or []:
        if k.proven or k.on_master:
            for n in [k.name, *k.aliases]:
                add(n)
    return allowed


def bold_candidates(ranked: list[str], master: MasterResume, known, lexicon) -> list[str]:
    """Only skills may be bold: JD terms that are a master skill or a proven Skills-page skill."""
    allowed = skill_term_set(master, known, lexicon)
    return [t for t in ranked if t.lower() in allowed or (lexicon.canonical(t) or "").lower() in allowed]


class JDError(ValueError):
    """The text given as a job description has nothing to tailor to."""


def analyze(master: MasterResume, jd: str, llm: CachedLLM, settings: Settings, *,
            company: str = "", role_title: str = "", industry: str = "",
            ctx: Context | None = None) -> TailoredResume:
    req, hidden_chars = extract.extract_requirements(llm, jd)
    if not req.all_terms():
        raise JDError("No skills, tools, certifications or keywords were found in that text, so there is "
                      "nothing to tailor to. Check that you pasted the whole job posting, not just a link "
                      "or the company blurb.")
    matcher = Matcher.from_requirements(req, settings.lexicon(), settings.scoring.preferred_factor)
    fit_result = fit(master, matcher)
    chosen_industry = industry or req.industry

    t = TailoredResume(
        run_id=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6],
        created_at=datetime.now(timezone.utc),
        company=company, role_title=role_title, industry=chosen_industry,
        jd_hash=extract.jd_hash(jd), master_hash=master_hash(master),
        prompt_version=f"{extract.PROMPT_VERSION}+{rw.PROMPT_VERSION}",
        model=llm.model, requirements=req, fit=fit_result,
        layout=master.layout,
    )
    t.audit_report = AuditReport()
    t.audit_report.add("jd_hidden_text_removed", True,
                       f"{hidden_chars} characters of hidden markup removed" if hidden_chars else "none found")
    t.audit_report.add("jd_isolated", True, "The JD was sent only to the extraction step.")
    place(t, master, settings, ctx)
    _apply_selection(t, master, matcher, settings)
    return t


@dataclass
class Context:
    """What placement and scoring read besides the run: the Skills database now, your
    work details, and how often your saved JDs asked for each term."""

    known: list[KnownSkill] | tuple[KnownSkill, ...] = ()
    profile: Profile | None = None
    demand: dict[str, int] | None = None
    jd_count: int = 0


def place(t: TailoredResume, master: MasterResume, settings: Settings, ctx: Context | None = None) -> None:
    """Work out placed skills, gaps and the match score from the current context."""
    ctx = ctx or Context()
    matcher = Matcher.from_requirements(t.requirements, settings.lexicon(), settings.scoring.preferred_factor)
    yours = [p for p in t.placed_skills if p.suggested_by == "you"]  # added by hand; kept if still proven
    t.placed_skills, t.gaps = place_skills(master, matcher, t.fit, t.industry, settings.frameworks(),
                                           ctx.known, settings.budget.fill_skills)
    proven = {k.id for k in ctx.known if k.proven}
    yours = [p for p in yours if p.skill_id in proven]
    mine = {p.skill_id for p in yours}
    # A skill you added stays yours, unless it now answers the JD; page filler never replaces it.
    t.placed_skills = [p for p in t.placed_skills if p.skill_id not in mine or p.suggested_by != "fill"]
    have = {p.skill_id for p in t.placed_skills}
    t.placed_skills += [p for p in yours if p.skill_id not in have]
    t.match = score_match(master, t.requirements, matcher, ctx.known, settings.scoring, ctx.profile,
                          ctx.demand, ctx.jd_count)
    a = t.audit_report
    a.checks = [c for c in a.checks if c.check != "skill_placement"]
    a.add("skill_placement", True, placement_detail(t))


def placement_detail(t: TailoredResume) -> str:
    asked = [p for p in t.placed_skills if p.suggested_by != "fill"]
    fill = [p for p in t.placed_skills if p.suggested_by == "fill"]
    parts = [f'{p.name} under "{p.category}": {p.reason}.' for p in asked]
    if fill:
        parts.append("Page filler, used only if page 2 is short: " + ", ".join(p.name for p in fill) + ".")
    if t.gaps:
        parts.append(f"{len(t.gaps)} left out as gaps: " + ", ".join(g.term for g in t.gaps) + ".")
    return " ".join(parts) or "Nothing to place: your skills lines already cover what the JD asks for."


def rewrite(t: TailoredResume, master: MasterResume, llm: CachedLLM, settings: Settings,
            *, ctx: Context | None = None) -> rw.RewriteOutcome:
    """Rephrase bullets. Pass ctx (the Skills database now) to place and score again first."""
    lexicon, rules = settings.lexicon(), settings.lint_rules()
    matcher = Matcher.from_requirements(t.requirements, lexicon, settings.scoring.preferred_factor)
    if ctx is not None:
        place(t, master, settings, ctx)
    ranked = bold_candidates(_apply_selection(t, master, matcher, settings), master,
                             ctx.known if ctx else [], lexicon)

    fitter = settings.line_fitter(master)
    outcome = rw.rewrite_bullets(
        t.bullets, llm, matcher, lexicon, rules,
        approved_for_bullets=[],
        approved_by_bullet=evidence_terms(t, matcher, ctx.known if ctx else []),
        bold_terms=ranked, fitter=fitter, max_bold=rules.max_bold_per_bullet,
    )
    t.bullets = outcome.bullets
    measure_lines(t, fitter)

    a = t.audit_report
    a.checks = [c for c in a.checks if c.check.startswith("jd_") or c.check == "skill_placement"]
    rewritten = sum(b.status == BulletStatus.rewritten for b in t.bullets)
    a.add("rewrite_ids_match", not outcome.id_mismatch,
          "Model returned exactly the ids it was given." if not outcome.id_mismatch
          else "Model returned different ids; unmatched bullets kept their original text.")
    a.add("facts_and_lint", True,
          f"{rewritten} rewritten and passed every check; {len(outcome.retried)} needed a retry; "
          f"{len(outcome.fell_back)} kept their original text.")
    if ctx is not None:
        proven = {k.id for k in ctx.known if k.proven and not k.on_master}
        orphans = orphan_issues(master, t.skill_ids, t.placed_skills, proven)
        a.add("no_orphan_skills", not orphans, "; ".join(i.message for i in orphans) or
              "Every skill is from your master skills lines or a proven skill on your Skills page.")
    over = [b.source_id for b in t.bullets if len(b.bold_terms) > rules.max_bold_per_bullet]
    a.add("bold_rules", not over, f"At most {rules.max_bold_per_bullet} terms bold per bullet.")
    if fitter is not None:
        a.add("line_fit", *line_fit_check(t, fitter))
    else:
        a.add("line_fit", False, "The resume's font files were not found, so line lengths were not measured.")
    if outcome.errors:
        a.add("llm_errors", False, " | ".join(outcome.errors))
    return outcome


def evidence_terms(t: TailoredResume, matcher: Matcher, known) -> dict[str, list[str]]:
    """Skills a rewrite may name in a bullet: proven skills the JD asks for, only in the
    bullets your Skills page records as their evidence. Never in any other bullet."""
    shown = {b.source_id for b in t.bullets}
    out: dict[str, list[str]] = {}
    for k in known:
        if not k.proven or not k.evidence_ids:
            continue
        names = [n for r in matcher.requirements for n in k.names()
                 if matcher.names_term(r, n) and not re.search(r"\d", n)]
        if not names:
            continue
        name = min(names, key=len)
        for sid in k.evidence_ids:
            if sid in shown and name not in out.get(sid, []):
                out.setdefault(sid, []).append(name)
    return out


def measure_lines(t: TailoredResume, fitter) -> None:
    """Record lines used and last-line width for every role and project bullet."""
    if fitter is None:
        return
    from tailor.render.linefit import kind_for

    for b in t.bullets:
        if not fitter.applies(b.parent_id):
            b.lines = b.last_line = None
            continue
        fit = fitter.measure(b.final_text, kind_for(b.parent_id), b.bold_terms)
        b.lines, b.last_line = fit.lines, fit.last_fill


def line_fit_check(t: TailoredResume, fitter) -> tuple[bool, str]:
    bad = [b for b in t.bullets if b.lines is not None and (
        b.lines > fitter.max_lines or (b.lines == 2 and (b.last_line or 0) < fitter.min_last_line))]
    measured = sum(1 for b in t.bullets if b.lines is not None)
    if not bad:
        return True, f"All {measured} bullets are 1 line, or 2 lines with a last line of at least " \
                     f"{round(100 * fitter.min_last_line)}%."
    return False, (f"{len(bad)} of {measured} bullets still break the line rule and are flagged in Review: "
                   + ", ".join(b.source_id for b in bad))
