"""Layer A: Resume Quality Score, 0 to 100, with line-level reasons.

Deterministic and local: no model calls, no network, well under a second. It
never sees a job description. Scoring works on a ResumeView, which holds only
what the reader sees (contact, headings, roles, shown lines, page fill and the
design), so a JD cannot reach it: change the JD and this score cannot move.

Weights and thresholds come from config/rubric.yaml. Every point lost is a
Deduction tied to a line (bullet_id) where there is one, so the UI can jump to
it. Fix hints only ask for facts you can verify; they never suggest a number.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Literal

from pydantic import BaseModel

from tailor.ats_audit.checks import STANDARD_BULLETS, date_styles, heading_key, section_names
from tailor.design import Design
from tailor.models import Contact, MasterResume, TailoredResume
from tailor.rubric import LABELS, Rubric
from tailor.scoring.ats_audit import RunAudit
from tailor.validate.facts import _is_year, extract_numbers
from tailor.validate.lint import LintRules, _phrase_re, _stem, first_verb, lint_bullet

Kind = Literal["summary", "role", "project", "education"]
CategoryKey = Literal["impact", "brevity_style", "growth_competency", "ats_hygiene"]

METRIC_HINT = ("If you know a real number for this line (how many, how often, how much time or money, "
               "what scale), add it. If you do not know one, leave the line as it is: never estimate.")


# ---------- what the reader sees ----------

class ViewBullet(BaseModel):
    id: str
    parent_id: str
    kind: Kind
    text: str
    lines: int | None = None  # measured wrapped lines, when known


class ViewRole(BaseModel):
    id: str
    title: str
    company: str
    dates: str | None = None


class ResumeView(BaseModel):
    """Everything Layer A may look at. Deliberately has no job description."""

    contact: Contact
    headings: list[str] = []
    roles: list[ViewRole] = []
    bullets: list[ViewBullet] = []
    other_dates: list[str] = []  # education and certification dates as written
    bullet_glyph: str = "•"
    page_fill: float | None = None  # length in pages, e.g. 1.93
    design: Design = Design()


def _headings(master: MasterResume, sections: list[str]) -> list[str]:
    return [master.order.headings.get(s, s.title()) for s in sections]


def view_from_master(master: MasterResume, design: Design | None = None) -> ResumeView:
    """The master resume, everything shown."""
    bullets = []
    if master.summary:
        bullets.append(ViewBullet(id=master.summary.source_id, parent_id="summary", kind="summary",
                                  text=master.summary.text))
    for r in master.roles:
        bullets += [ViewBullet(id=b.source_id, parent_id=r.source_id, kind="role", text=b.text) for b in r.bullets]
    for p in master.projects:
        bullets += [ViewBullet(id=b.source_id, parent_id=p.source_id, kind="project", text=b.text)
                    for b in p.bullets]
    return ResumeView(
        contact=master.contact,
        headings=_headings(master, [s for s in master.order.sections if _has_section(master, s)]),
        roles=[ViewRole(id=r.source_id, title=r.title, company=r.company, dates=r.dates) for r in master.roles],
        bullets=bullets,
        other_dates=_other_dates(master, [e.source_id for e in master.education],
                                 [c.source_id for c in master.certifications]),
        bullet_glyph=master.layout.bullet_glyph,
        design=design or Design(),
    )


def view_from_tailored(t: TailoredResume, master: MasterResume) -> ResumeView:
    """A tailored resume as exported: only shown lines, in output order, with its design.

    Reads t.bullets, ids, page fill and design. Never reads t.requirements, t.match,
    t.fit or anything else that came from the job description.
    """
    hidden = set(t.dropped_ids) | set(t.excluded_ids) | set(t.design.hidden_bullets)
    kinds: dict[str, Kind] = {r.source_id: "role" for r in master.roles}
    kinds |= {p.source_id: "project" for p in master.projects}
    kinds |= {e.source_id: "education" for e in master.education}
    kinds["summary"] = "summary"
    bullets = [ViewBullet(id=b.source_id, parent_id=b.parent_id, kind=kinds.get(b.parent_id, "role"),
                          text=b.final_text, lines=b.lines)
               for b in t.bullets if b.source_id not in hidden and b.parent_id not in hidden]
    roles = {r.source_id: r for r in master.roles}
    shown_roles = [roles[i] for i in t.role_ids if i in roles and i not in hidden]
    sections = [s for s in master.order.sections if s not in t.design.hidden_sections and _has_section(master, s)]
    return ResumeView(
        contact=master.contact,
        headings=_headings(master, sections),
        roles=[ViewRole(id=r.source_id, title=r.title, company=r.company, dates=r.dates) for r in shown_roles],
        bullets=bullets,
        other_dates=_other_dates(master, t.education_ids, t.certification_ids),
        bullet_glyph=t.layout.bullet_glyph,
        page_fill=t.page_fill,
        design=t.design,
    )


def _has_section(master: MasterResume, key: str) -> bool:
    return bool({"summary": master.summary, "skills": master.skills, "experience": master.roles,
                 "projects": master.projects, "education": master.education,
                 "certifications": master.certifications}.get(key))


def _other_dates(master: MasterResume, edu_ids: list[str], cert_ids: list[str]) -> list[str]:
    out = [e.right_text for e in master.education if e.source_id in edu_ids and e.right_text]
    out += [c.date for c in master.certifications if c.source_id in cert_ids and c.date]
    return out


# ---------- the score ----------

class Deduction(BaseModel):
    bullet_id: str | None = None
    check_id: str
    category: CategoryKey
    severity: Literal["info", "warning", "error"] = "warning"
    point_delta: float  # negative: points lost on the 0-100 scale
    reason: str
    fix_hint: str = ""


class CategoryScore(BaseModel):
    key: CategoryKey
    label: str
    points: float
    max_points: float
    notes: list[str] = []


class QualityScore(BaseModel):
    score: float
    band: str
    seniority: str
    categories: list[CategoryScore]
    deductions: list[Deduction]
    notes: list[str] = []  # what was not checked and why


class _Tally:
    """Collects raw deductions (rubric points), then applies per-check caps and scaling."""

    def __init__(self):
        self.items: dict[tuple[str, str], list[Deduction]] = defaultdict(list)
        self.caps: dict[tuple[str, str], float] = {}

    def add(self, cat: CategoryKey, check: str, pts: float, reason: str, hint: str = "",
            bullet_id: str | None = None, severity: str = "warning", cap: float | None = None) -> None:
        if pts <= 0:
            return
        self.items[(cat, check)].append(Deduction(bullet_id=bullet_id, check_id=check, category=cat,
                                                  severity=severity, point_delta=-pts, reason=reason,
                                                  fix_hint=hint))
        if cap is not None:
            self.caps[(cat, check)] = cap

    def capped(self, cat: CategoryKey) -> list[Deduction]:
        out = []
        for (c, check), items in self.items.items():
            if c != cat:
                continue
            total = -sum(d.point_delta for d in items)
            cap = self.caps.get((c, check))
            factor = cap / total if cap is not None and total > cap else 1.0
            out += [d.model_copy(update={"point_delta": d.point_delta * factor}) for d in items]
        return out


def score_quality(view: ResumeView, rules: LintRules, rubric: Rubric, ats: RunAudit | None = None) -> QualityScore:
    tally = _Tally()
    notes: dict[str, list[str]] = defaultdict(list)
    seniority = view.design.seniority
    work = [b for b in view.bullets if b.kind in ("role", "project")]

    _impact(view, work, rules, rubric, tally, notes)
    _brevity(view, work, rules, rubric, tally, notes)
    _growth(view, rubric, tally, notes)
    critical = _ats(view, rubric, ats, tally, notes)

    points = rubric.category_points(seniority)
    categories, deductions = [], []
    for key in Rubric.CATEGORIES:
        base = rubric.base_points(key)
        scale = points[key] / base  # rubric points -> 0-100 points for this seniority
        items = [d.model_copy(update={"point_delta": round(d.point_delta * scale, 2)}) for d in tally.capped(key)]
        lost = -sum(d.point_delta for d in items)
        got = max(0.0, points[key] - lost)
        if key == "ats_hygiene" and critical:
            ceiling = points[key] * rubric.critical_cap
            if got > ceiling:
                items.append(Deduction(check_id="ats_critical_cap", category="ats_hygiene", severity="error",
                                       point_delta=round(ceiling - got, 2),
                                       reason="Capped: " + "; ".join(critical),
                                       fix_hint="Fix the red ATS items first; an ATS may not read this file."))
                got = ceiling
        categories.append(CategoryScore(key=key, label=LABELS[key],
                                        points=round(got, 1), max_points=round(points[key], 1),
                                        notes=notes.get(key, [])))
        deductions += items
    total = round(sum(c.points for c in categories), 1)
    deductions.sort(key=lambda d: d.point_delta)
    return QualityScore(score=total, band=rubric.band(total), seniority=seniority, categories=categories,
                        deductions=deductions, notes=[n for k in Rubric.CATEGORIES for n in notes.get(k, [])])


# ---------- categories ----------

def _has_metric(text: str) -> bool:
    return any(not _is_year(n) for n in extract_numbers(text))


def _is_current(dates: str | None) -> bool:
    return bool(dates and re.search(r"\b(present|current|now|ongoing)\b", dates, re.IGNORECASE))


def _impact(view: ResumeView, work: list[ViewBullet], rules: LintRules, rubric: Rubric, tally: _Tally,
            notes: dict) -> None:
    cfg = rubric.checks("impact")
    if not work:
        notes["impact"].append("No experience or project lines to score.")
        return

    # Share of lines with a verifiable number.
    missing = [b for b in work if not _has_metric(b.text)]
    target = float(cfg["metric_target"])
    allowed = len(work) * (1 - target)
    excess = max(0.0, len(missing) - allowed)
    if excess and missing:
        total = min(float(cfg["metric_points"]), float(cfg["metric_points"]) * excess / (len(work) * target))
        for b in missing:
            tally.add("impact", "missing_metric", total / len(missing), "No number shows the scale or result.",
                      METRIC_HINT, b.id, "info")
    share = 1 - len(missing) / len(work)
    notes["impact"].append(f"{share:.0%} of lines have a number (full credit at {target:.0%}).")

    # Weak or duty openers.
    w = cfg["weak_opener"]
    openers = [(re.compile(r"\W*" + re.escape(o) + r"\b", re.I), o) for o in rubric.lists["weak_duty_openers"]]
    for b in work:
        duty = next((o for rx, o in openers if rx.match(b.text)), None)
        weak = next((i for i in lint_bullet(b.text, rules, b.id) if i.code == "weak_verb"), None)
        message = f'Starts with a duty, not an action ("{duty}").' if duty else weak.message if weak else None
        if message:
            tally.add("impact", "weak_opener", w["each"], message,
                      "Start with the action you took, such as Built, Triaged, Configured or Wrote.", b.id,
                      cap=w["cap"])

    # The same opening verb used too often.
    r = cfg["repeated_opener"]
    seen: Counter[str] = Counter()
    for b in work:
        v = first_verb(b.text)
        if not v:
            continue
        seen[v] += 1
        if seen[v] > int(rubric.thresholds["max_verb_repeats"]):
            tally.add("impact", "repeated_opener", r["each"], f'"{v.title()}" starts {seen[v]} lines.',
                      "Use a verb that says what was different about this piece of work.", b.id, cap=r["cap"])

    # Tense: past roles in the past tense; no mixed tense within a line.
    tcfg = cfg["tense"]
    current = {r.id for r in view.roles if _is_current(r.dates)}
    for b in work:
        v = first_verb(b.text)
        mixed = any(i.code == "mixed_tense" for i in lint_bullet(b.text, rules, b.id))
        present = v.endswith("ing") or (v.endswith("s") and not v.endswith("ss") and len(v) > 3)
        if mixed:
            tally.add("impact", "tense", tcfg["each"], "Mixes past and present tense.",
                      "Keep the whole line in one tense.", b.id, cap=tcfg["cap"])
        elif b.kind == "role" and b.parent_id not in current and present:
            tally.add("impact", "tense", tcfg["each"], f'A past role written in the present ("{v}").',
                      "Use the past tense for roles you have left.", b.id, cap=tcfg["cap"])

    # Too short to show action, context and result.
    t = cfg["thin_bullet"]
    for b in work:
        if len(b.text.split()) < t["min_words"]:
            tally.add("impact", "thin_bullet", t["each"], "Very short: the tool, context or result is missing.",
                      "Say what you used and what it changed, with facts you already have.", b.id, cap=t["cap"])


_PASSIVE = re.compile(r"\b(was|were|been|being|is|are|got)\s+(\w+ed|built|done|made|run|given|taken|written|"
                      r"chosen|seen|shown|known|held|led)\b", re.I)


def _target_pages(view: ResumeView) -> int:
    t = view.design.page_target
    if t in (1, 2):
        return int(t)
    if view.page_fill is not None:
        return 2 if view.page_fill > 1.0 else 1
    return 1 if sum(len(b.text.split()) for b in view.bullets) < 625 else 2


def _brevity(view: ResumeView, work: list[ViewBullet], rules: LintRules, rubric: Rubric, tally: _Tally,
             notes: dict) -> None:
    cfg = rubric.checks("brevity_style")
    th = rubric.thresholds
    pages = _target_pages(view)

    # Page fill versus the target.
    cap = float(cfg["page_fit"]["cap"])
    if view.page_fill is None:
        notes["brevity_style"].append("Page fill not measured yet: export to include it.")
    else:
        f = view.page_fill
        bands = [(0.88, 1.0)] if pages == 1 else [(1.70, 2.0)]
        if view.design.page_target == "auto":
            bands = [(0.88, 1.0), (1.70, 2.0)]
        d = min(0.0 if lo <= f <= hi else min(abs(f - lo), abs(f - hi)) for lo, hi in bands)
        if d > 0:
            where = ("a little onto page 2" if 1.0 < f <= 1.35 else "leaves page 2 half empty" if 1.35 < f <= 1.55
                     else "short of a full page" if f < 0.88 else "longer than the target" if f > 2.0
                     else "between one and two full pages")
            tally.add("brevity_style", "page_fit", min(cap, cap * d / 0.5), f"Length is {f:.2f} pages: {where}.",
                      "Use the page target and fit tools; hide or restore lines with the tick boxes.",
                      severity="warning")

    # Lines per role.
    b = cfg["bullets_per_role"]
    lo_b, hi_b = int(th["bullets_per_role_min"]), int(th["bullets_per_role_max"])
    per_role = Counter(x.parent_id for x in work if x.kind == "role")
    for r in view.roles:
        n = per_role.get(r.id, 0)
        if n < lo_b or n > hi_b:
            tally.add("brevity_style", "bullets_per_role", b["each"],
                      f"{r.title}, {r.company} has {n} lines ({lo_b} to {hi_b} reads best).",
                      "Add a line from your master or hide the weakest one." if n < lo_b
                      else "Hide the least relevant line for this application.", cap=b["cap"], severity="info")

    # Wrapped lines.
    wl = cfg["wrapped_lines"]
    unmeasured = 0
    for x in work:
        if x.lines is None:
            unmeasured += 1
        elif x.lines > wl["max_lines"]:
            tally.add("brevity_style", "wrapped_lines", wl["each"], f"Wraps to {x.lines} lines.",
                      "Cut filler words; keep every number, tool and result.", x.id, cap=wl["cap"])
    if work and unmeasured == len(work):
        notes["brevity_style"].append("Line wrapping not measured (needs the resume's font files).")

    # Word count.
    wc = cfg["word_count"]
    words = sum(len(x.text.split()) for x in view.bullets)
    lo, hi = th["word_targets"]["one_page"] if pages == 1 else th["word_targets"]["two_page"]
    if view.design.seniority in ("senior", "exec"):
        lo, hi = lo * wc["senior_scale"], hi * wc["senior_scale"]
    frac = (lo - words) / lo if words < lo else (words - hi) / hi if words > hi else 0.0
    if frac > 0:
        tally.add("brevity_style", "word_count", min(float(wc["cap"]), wc["cap"] * frac * 2.5),
                  f"{words} words in lines; {lo:.0f} to {hi:.0f} suits {pages} page(s).",
                  "Restore lines from your master." if words < lo else "Shorten or hide the least relevant lines.",
                  severity="info")
    notes["brevity_style"].append(f"{words} words in lines (aim {lo:.0f} to {hi:.0f} for {pages} page(s)).")

    # Filler, buzzwords, passive voice, pronouns.
    filler = [(_phrase_re(f), f) for f in rubric.lists["filler_words"]]
    buzz = [(_phrase_re(f), f) for f in rubric.lists["cliches_buzzwords"]]
    pronouns = {p.lower() for p in rubric.lists["personal_pronouns"]}
    for x in view.bullets:
        for rx, word in filler:
            if rx.search(x.text):
                tally.add("brevity_style", "filler", cfg["filler"]["each"], f'Filler: "{word}".',
                          "Delete it; the line says the same without it.", x.id, cap=cfg["filler"]["cap"],
                          severity="info")
        cliches = [f'Cliche: "{word}".' for rx, word in buzz if rx.search(x.text)]
        cliches += [i.message for i in lint_bullet(x.text, rules, x.id) if i.code == "buzzword"]
        for message in dict.fromkeys(cliches):
            tally.add("brevity_style", "buzzword", cfg["buzzword"]["each"], message,
                      "Replace it with what you actually did.", x.id, cap=cfg["buzzword"]["cap"],
                      severity="info")
        if m := _PASSIVE.search(x.text):
            tally.add("brevity_style", "passive", cfg["passive"]["each"], f'Passive voice: "{m.group(0)}".',
                      "Say who did it: start with your action.", x.id, cap=cfg["passive"]["cap"], severity="info")
        found = [w for w in re.findall(r"[A-Za-z]+", x.text) if (w == "I" or (w.islower() and w in pronouns))]
        if found:
            tally.add("brevity_style", "pronoun", cfg["pronoun"]["each"], f'Personal pronoun: "{found[0]}".',
                      "Resumes drop I, me, my and we: start with the verb.", x.id, cap=cfg["pronoun"]["cap"])

    # Long prose blocks (usually the summary).
    pb = cfg["prose_block"]
    for x in view.bullets:
        max_lines = int(th["max_prose_lines"])
        long_ = x.lines > max_lines if x.lines is not None else len(x.text.split()) > 20 * max_lines
        if long_:
            tally.add("brevity_style", "prose_block", pb["each"],
                      f"A block of more than {max_lines} lines is skimmed past.",
                      "Split it, or keep the two strongest sentences.", x.id, cap=pb["cap"])


def _growth(view: ResumeView, rubric: Rubric, tally: _Tally, notes: dict) -> None:
    profile = rubric.profile(view.design.seniority)
    scope_mult = rubric.checks("growth_competency")["scope_multipliers"]
    signals = dict(rubric.lists["competency_signals"]) | {"scope": []}
    weights = dict(profile["competency_multipliers"]) | {
        "scope": float(scope_mult.get(view.design.seniority, scope_mult.get("mid", 1.0)))}
    total_w = sum(float(weights.get(n, 1.0)) for n in signals) or 1.0
    base = rubric.base_points("growth_competency")
    text = " ".join(b.text for b in view.bullets).lower()
    stems = {_stem(w) for w in re.findall(r"[a-z][a-z-]*", text)}
    found, missing = [], []
    for name, words in signals.items():
        if name == "scope":
            companies = Counter(r.company.lower() for r in view.roles)
            ok = len(view.roles) >= 2 or any(n >= 2 for n in companies.values())
        else:
            ok = any((_stem(w.lower()) in stems) if " " not in w else (w.lower() in text) for w in words)
        (found if ok else missing).append(name)
        if not ok:
            pts = base * float(weights.get(name, 1.0)) / total_w
            hint = ("Show more than one role or a promotion, if you have one." if name == "scope" else
                    f"If you did this, say so in a line you already have (for example: {', '.join(words[:3])}). "
                    f"Never add something you did not do.")
            tally.add("growth_competency", f"signal_{name}", pts, f"No sign of {name}.", hint, severity="info")
    notes["growth_competency"].append(f"Shown: {', '.join(found) or 'none'}.")


def _ats(view: ResumeView, rubric: Rubric, ats: RunAudit | None, tally: _Tally, notes: dict) -> list[str]:
    """Content-side hygiene from the view, plus Layer C findings on the exported files.

    Layer C (tailor.ats_audit) is the only file parser. Findings whose check_id is
    listed in layer_a.checks.ats_hygiene.critical_findings cap this category when
    they fail; column_order_integrity caps it only when text is actually scrambled
    (RunAudit.scrambled), otherwise it is an ordinary warning deduction.
    """
    cfg = rubric.checks("ats_hygiene")
    critical: list[str] = []

    c = view.contact
    if not c.email and not c.phone:
        tally.add("ats_hygiene", "missing_contact", cfg["missing_contact"], "No email or phone number.",
                  "Add the email and phone you use for applications.", severity="error")
        critical.append("no contact details")
    elif not c.email or not c.phone:
        tally.add("ats_hygiene", "missing_contact", cfg["missing_contact"] / 2,
                  f"No {'email' if not c.email else 'phone number'}.", "Add it to the contact line.")

    std = section_names(rubric.layer_c) | {heading_key(h) for h in cfg["extra_standard_headings"]}
    nh = cfg["nonstandard_heading"]
    for h in view.headings:
        if heading_key(h) not in std:
            tally.add("ats_hygiene", "nonstandard_heading", nh["each"], f'Heading "{h}" is not a standard one.',
                      "Use Summary, Work Experience, Education, Skills or Certifications.", cap=nh["cap"],
                      severity="info")

    dated = "\n".join([r.dates or "" for r in view.roles] + view.other_dates)
    styles = date_styles(dated, rubric.layer_c["accepted_date_formats"])
    if len(styles) > 1:
        examples = "; ".join(f"{k}: {v[0]}" for k, v in sorted(styles.items()))
        tally.add("ats_hygiene", "mixed_dates", cfg["mixed_dates"], "Dates use more than one format: " + examples,
                  "Write every date the same way, such as Jan 2024 - Mar 2025.")

    if view.bullet_glyph.strip() and view.bullet_glyph.strip() not in STANDARD_BULLETS:
        tally.add("ats_hygiene", "decorative_bullets", cfg["decorative_bullets"],
                  f'Bullet symbol "{view.bullet_glyph}" may be dropped or garbled.', "Use a plain round bullet.")
    eb = cfg["empty_bullet"]
    for b in view.bullets:
        if not b.text.strip():
            tally.add("ats_hygiene", "empty_bullet", eb["each"], "Empty line.", "Remove it.", b.id, cap=eb["cap"])

    if ats is None or not ats.reports:
        notes["ats_hygiene"].append("File checks not run yet (export, then run the ATS audit).")
        return critical
    fc = cfg["file_finding"]
    crit_ids = set(cfg["critical_findings"])
    # The view already scores these from content; do not count them twice.
    covered = {"standard_section_headings", "date_format_consistency", "bullet_hygiene"}
    for fmt, f in ats.findings():
        if f.check_id in covered:
            continue
        tally.add("ats_hygiene", f"file_{f.check_id}", fc[f.severity], f"{fmt.upper()}: {f.title}. {f.detail}",
                  f.fix_hint, severity="error" if f.severity == "fail" else "warning", cap=fc["cap"])
        if f.check_id == "column_order_integrity":
            if f.check_id in crit_ids and ats.scrambled(fmt):
                critical.append(f"{fmt.upper()}: reading order is scrambled")
        elif f.check_id in crit_ids and f.severity == "fail":
            critical.append(f"{fmt.upper()}: {f.title.lower()}")
    notes["ats_hygiene"].append("File checks: " + ", ".join(
        f"{fmt.upper()} {r.overall_status}" for fmt, r in ats.reports.items()) + ".")
    return list(dict.fromkeys(critical))


# ---------- convenience ----------

def score_run(t: TailoredResume, master: MasterResume, rules: LintRules, rubric: Rubric,
              ats: RunAudit | None = None) -> QualityScore:
    return score_quality(view_from_tailored(t, master), rules, rubric, ats)


def score_master(master: MasterResume, rules: LintRules, rubric: Rubric, design: Design | None = None,
                 ats: RunAudit | None = None) -> QualityScore:
    return score_quality(view_from_master(master, design), rules, rubric, ats)
