"""Quality review: run sample postings through the whole pipeline and report on the writing.

For each sample it analyzes, rewrites and exports exactly as the app does, saves
every page of the PDF as an image, and writes a report a person can check like a
recruiter would: every line before and after, its opening verb, bold terms and any
rule it breaks, plus totals across samples. Everything goes to data/quality
(your own resume, so it is never committed).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from tailor.models import BulletStatus, MasterResume, TailoredResume
from tailor.validate.lint import LintRules, check_outcomes, check_repeats, first_verb, lint_bullet, lint_variety


@dataclass
class Card:
    """What a recruiter would notice, counted."""

    sample: str
    match: float | None = None
    verdict: str = ""
    pages: int | None = None
    fill: float | None = None
    lines: int = 0
    rewritten: int = 0
    fell_back: int = 0
    weak_openings: list[str] = field(default_factory=list)
    repeated_verbs: list[str] = field(default_factory=list)
    style_breaks: list[str] = field(default_factory=list)  # banned phrases, buzzwords, dashes
    invented_outcomes: list[str] = field(default_factory=list)
    patterns: list[str] = field(default_factory=list)
    bold_over: list[str] = field(default_factory=list)
    bold_not_skill: list[str] = field(default_factory=list)
    failed_checks: list[str] = field(default_factory=list)

    @property
    def problems(self) -> int:
        return (len(self.weak_openings) + len(self.repeated_verbs) + len(self.style_breaks)
                + len(self.invented_outcomes) + len(self.bold_over) + len(self.bold_not_skill)
                + len(self.failed_checks))


def shown(t: TailoredResume) -> list:
    gone = set(t.dropped_ids) | set(t.excluded_ids)
    return [b for b in t.bullets if b.source_id not in gone and b.parent_id not in gone]


def score_card(name: str, t: TailoredResume, master: MasterResume, rules: LintRules,
               skill_terms: set[str]) -> Card:
    card = Card(name, t.match.score if t.match else None, t.match.verdict if t.match else "",
                t.page_count, t.page_fill)
    lines = shown(t)
    card.lines = len(lines)
    card.rewritten = sum(b.status == BulletStatus.rewritten for b in lines)
    card.fell_back = sum(b.status == BulletStatus.fallback for b in lines)
    groups: dict[str, list[tuple[str, str]]] = {}
    for b in lines:
        if b.parent_id != "summary":
            groups.setdefault(b.parent_id, []).append((b.source_id, b.final_text))
        for i in lint_bullet(b.final_text, rules, b.source_id):
            (card.weak_openings if i.code == "weak_verb" else card.style_breaks).append(f"{b.source_id}: {i.message}")
        card.invented_outcomes += [f"{b.source_id}: {i.message}"
                                   for i in check_outcomes(b.original_text, b.final_text, rules, b.source_id)]
        card.style_breaks += [f"{b.source_id}: {i.message}"
                              for i in check_repeats(b.original_text, b.final_text, b.source_id)]
        if len(b.bold_terms) > rules.max_bold_per_bullet:
            card.bold_over.append(f"{b.source_id}: {len(b.bold_terms)} bold terms")
        card.bold_not_skill += [f'{b.source_id}: "{x}"' for x in b.bold_terms if x.lower() not in skill_terms]
    for i in lint_variety(groups, rules):
        (card.repeated_verbs if i.bullet_id else card.patterns).append(
            f"{i.bullet_id + ': ' if i.bullet_id else ''}{i.message}")
    card.failed_checks = [f"{c.check}: {c.detail}" for c in t.audit_report.checks if not c.passed]
    return card


def report(card: Card, t: TailoredResume, master: MasterResume, images: list[Path]) -> str:
    names = {r.source_id: f"{r.title}, {r.company}" for r in master.roles}
    names |= {p.source_id: p.name for p in master.projects}
    names |= {e.source_id: e.degree for e in master.education} | {"summary": "Summary"}
    out = [f"# {card.sample}", ""]
    out.append(f"Match {card.match:.0f} ({card.verdict}); {card.pages} page(s), fill {card.fill}; "
               f"{card.lines} lines shown, {card.rewritten} rewritten, {card.fell_back} kept as master "
               f"after failing checks." if card.match is not None else f"{card.lines} lines shown.")
    out += ["", "Pages: " + ", ".join(p.name for p in images), ""]
    sections = [("Weak openings", card.weak_openings), ("Repeated verbs", card.repeated_verbs),
                ("Banned phrases, buzzwords, dashes", card.style_breaks),
                ("Results not in the master line", card.invented_outcomes), ("Same sentence pattern", card.patterns),
                ("Too much bold", card.bold_over), ("Bold that is not a skill", card.bold_not_skill),
                ("Failed checks", card.failed_checks)]
    for title, items in sections:
        out.append(f"## {title}: {len(items) or 'none'}")
        out += [f"- {x}" for x in items]
        out.append("")
    out.append("## Lines")
    verbs = Counter(first_verb(b.final_text) for b in shown(t) if b.parent_id != "summary")
    out.append("Opening verbs: " + ", ".join(f"{v} x{n}" if n > 1 else v for v, n in verbs.most_common()))
    out.append("")
    last = None
    for b in shown(t):
        if b.parent_id != last:
            out += ["", f"### {names.get(b.parent_id, b.parent_id)}"]
            last = b.parent_id
        bold = f" [bold: {', '.join(b.bold_terms)}]" if b.bold_terms else ""
        out.append(f"- ({b.status.value}) {b.final_text}{bold}")
        if b.final_text != b.original_text:
            out.append(f"  - master: {b.original_text}")
        out += [f"  - note: {i.message}" for i in b.issues]
    return "\n".join(out) + "\n"


def summary(cards: list[Card]) -> str:
    head = ("| Sample | Match | Pages | Rewritten | Kept | Weak | Repeats | Style | Invented | Bold | Checks |\n"
            "|---|---|---|---|---|---|---|---|---|---|---|")
    rows = [f"| {c.sample} | {'' if c.match is None else f'{c.match:.0f} {c.verdict}'} | {c.pages} ({c.fill}) | "
            f"{c.rewritten}/{c.lines} | {c.fell_back} | {len(c.weak_openings)} | {len(c.repeated_verbs)} | "
            f"{len(c.style_breaks)} | {len(c.invented_outcomes)} | {len(c.bold_over) + len(c.bold_not_skill)} | "
            f"{len(c.failed_checks)} |" for c in cards]
    return "\n".join(["# Quality review", "", head, *rows, ""])


def slug(path: Path) -> str:
    return re.sub(r"[^a-z0-9]+", "-", path.stem.lower()).strip("-")
