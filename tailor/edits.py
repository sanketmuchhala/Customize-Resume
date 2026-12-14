"""Edits on the export page: one small, checked change at a time.

Every change, whether typed inline or proposed by the chat, is an EditOp. Each op
is checked against the same validator as the rewrite (no new numbers, dates,
tools or names; no banned phrases or characters), plus line fit and verb variety
as warnings. An op that fails is never applied; instead the closest version of it
that passes is offered, so a refusal always comes with something you can use.

Nothing here can add content that is not in the master resume or the Skills page:
lines can only be reworded (and checked against their master text), removed,
restored from the master, or reordered, and skills can only come from your master
skills lines or proven skills on the Skills page.
"""

from __future__ import annotations

import difflib
import re
from typing import Literal

from pydantic import BaseModel

from tailor.config import Settings
from tailor.models import BulletStatus, Issue, MasterResume, PlacedSkill, Severity, TailoredBullet, TailoredResume
from tailor.pipeline.match import Matcher
from tailor.pipeline.placement import KnownSkill, skill_line_for
from tailor.pipeline.rewrite import LINE_CODES, apply_bold, validate_rewrite
from tailor.pipeline.select import orphan_issues, select
from tailor.render.linefit import kind_for
from tailor.validate.lint import lint_variety

OpName = Literal["set_bullet", "revert_bullet", "remove", "restore", "move", "add_skill"]
MAX_TEXT = 600
STYLE_ONLY = {"weak_verb", "mixed_tense"}  # warnings for hand edits; the rewrite treats them as errors


class EditOp(BaseModel):
    op: OpName
    id: str = ""  # bullet, role, project, master skill id, or "dbskill:N"
    text: str = ""  # set_bullet
    to: int | None = None  # move: new position among its siblings, 0-based
    name: str = ""  # add_skill
    category: str = ""  # add_skill: the skills line; empty picks the best one


class OpResult(BaseModel):
    op: EditOp
    ok: bool
    summary: str  # "Reword Acme Pay, line 2"
    before: str = ""
    after: str = ""
    diff: list[tuple[str, str]] = []  # ("eq" | "del" | "ins", text)
    issues: list[Issue] = []  # errors block the op; warnings are shown with it
    reason: str = ""  # why it was refused
    alternative: EditOp | None = None  # the closest op that passes
    alternative_note: str = ""
    alternative_diff: list[tuple[str, str]] = []


class EditRefused(ValueError):
    def __init__(self, results: list[OpResult]):
        super().__init__("; ".join(r.reason for r in results if not r.ok))
        self.results = results


# ---------- text helpers ----------

_TOKENS = re.compile(r"\s+|\w+(?:[.'-]\w+)*|[^\w\s]")


def word_diff(a: str, b: str) -> list[tuple[str, str]]:
    """A word-level diff as ("eq" | "del" | "ins", text) runs."""
    x, y = _TOKENS.findall(a), _TOKENS.findall(b)
    out: list[tuple[str, str]] = []

    def push(kind: str, text: str) -> None:
        if not text:
            return
        if out and out[-1][0] == kind:
            out[-1] = (kind, out[-1][1] + text)
        else:
            out.append((kind, text))

    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes():
        if tag == "equal":
            push("eq", "".join(x[i1:i2]))
        else:
            push("del", "".join(x[i1:i2]))
            push("ins", "".join(y[j1:j2]))
    return out


def clean_text(text: str) -> str:
    return " ".join((text or "").split())[:MAX_TEXT]


def _quoted(issues: list[Issue]) -> list[str]:
    """The terms named in fact issues, e.g. 'Adds "Kubernetes", which ...' -> Kubernetes."""
    out = []
    for i in issues:
        m = re.search(r'"([^"]+)"', i.message)
        if m and i.code in ("new_number", "new_date", "new_term", "new_outcome"):
            out.append(m.group(1))
    return out


def _drop_clauses(text: str, bad: list[str]) -> str:
    """Remove the comma or semicolon clauses that hold any of the bad terms."""
    parts = re.split(r"(?<=[,;])\s+|\s+(?=\b(?:and|while|with|using|via)\b)", text)
    keep = [p for p in parts if not any(re.search(rf"(?<!\w){re.escape(b)}(?!\w)", p, re.I) for b in bad)]
    if not keep or len(keep) == len(parts):
        return ""
    out = " ".join(keep).strip()
    out = re.sub(r"[,;]\s*$", "", out).rstrip()
    out = re.sub(r"\s+(and|while|with|using|via)$", "", out).rstrip(" ,;")
    if text.rstrip().endswith(".") and not out.endswith("."):
        out += "."
    return out


def _fix_chars(text: str, banned_chars: list[str]) -> str:
    for ch in banned_chars:
        text = re.sub(rf"\s*{re.escape(ch)}\s*", ", ", text)
    return clean_text(text.replace(", ,", ","))


# ---------- the editor ----------


class Editor:
    """Checks and applies ops to a working copy of a run."""

    def __init__(self, t: TailoredResume, master: MasterResume, settings: Settings,
                 known: list[KnownSkill] | None = None):
        self.t = t.model_copy(deep=True)
        self.master = master
        self.settings = settings
        self.known = known or []
        self.lexicon, self.rules = settings.lexicon(), settings.lint_rules()
        self.fitter = settings.line_fitter(master)
        self.matcher = Matcher.from_requirements(t.requirements, self.lexicon, settings.scoring.preferred_factor)
        self._ranked: list[str] | None = None
        self.master_bullets = master.all_bullets()
        self.parent_of = {}
        if master.summary:
            self.parent_of[master.summary.source_id] = "summary"
        for r in master.roles:
            for b in r.bullets:
                self.parent_of[b.source_id] = r.source_id
        for p in master.projects:
            for b in p.bullets:
                self.parent_of[b.source_id] = p.source_id
        for e in master.education:
            for b in e.details:
                self.parent_of[b.source_id] = e.source_id
        self.skills = {s.source_id: s for s in master.skills}

    # ----- naming -----

    def where(self, item_id: str) -> str:
        """A plain name for a line or item, e.g. "Acme Pay, line 2"."""
        if item_id.startswith("dbskill:"):
            p = next((p for p in self.t.placed_skills if p.key == item_id), None)
            return f'"{p.name}" on the {p.category} line' if p else "a skill"
        if item_id in self.skills:
            s = self.skills[item_id]
            return f'"{s.name}" on the {s.category} line'
        for r in self.master.roles:
            if r.source_id == item_id:
                return f"{r.company} ({r.title})"
        for p in self.master.projects:
            if p.source_id == item_id:
                return f"project {p.name}"
        parent = self.parent_of.get(item_id)
        if parent is None:
            return item_id
        if parent == "summary":
            return "the summary"
        siblings = [b.source_id for b in self.t.bullets if b.parent_id == parent]
        n = siblings.index(item_id) + 1 if item_id in siblings else None
        return f"{self.where(parent)}, line {n}" if n else f"a line from {self.where(parent)}"

    # ----- shared checks -----

    @property
    def approved(self) -> list[str]:
        return [p.name for p in self.t.placed_skills if p.suggested_by not in ("fill",)]

    def ranked(self) -> list[str]:
        if self._ranked is None:
            from tailor.pipeline.run import bold_candidates

            ranked = select(self.master, self.matcher, self.t.placed_skills, self.settings.budget,
                            self.settings.scoring).ranked_terms
            self._ranked = bold_candidates(ranked, self.master, self.known, self.lexicon)
        return self._ranked

    def text_issues(self, b: TailoredBullet, text: str) -> tuple[list[Issue], list[Issue]]:
        """(errors, warnings) for text as the new wording of bullet b."""
        found = validate_rewrite(b.original_text, text, self.approved, self.lexicon, self.rules, b.source_id)
        # A weak opening verb is refused in the model's rewrites but only flagged in yours.
        found = [i.model_copy(update={"severity": Severity.warning}) if i.code in STYLE_ONLY else i for i in found]
        errors = [i for i in found if i.severity == Severity.error]
        warnings = [i for i in found if i.severity != Severity.error]
        if self.fitter is not None and self.fitter.applies(b.parent_id):
            bold = [t for t in b.bold_terms if t.lower() in text.lower()]
            warnings += [i.model_copy(update={"severity": Severity.warning})
                         for i in self.fitter.issues(text, kind_for(b.parent_id), b.source_id, bold)]
        groups: dict[str, list[tuple[str, str]]] = {}
        for x in self.t.bullets:
            if x.parent_id != "summary" and x.source_id not in self.t.excluded_ids:
                groups.setdefault(x.parent_id, []).append(
                    (x.source_id, text if x.source_id == b.source_id else x.final_text))
        warnings += [i.model_copy(update={"severity": Severity.warning})
                     for i in lint_variety(groups, self.rules) if i.bullet_id == b.source_id]
        return errors, warnings

    def closest_valid(self, b: TailoredBullet, wanted: str, errors: list[Issue]) -> tuple[str, str] | None:
        """The passing text nearest to what was asked for, with a note on what changed."""
        bad = _quoted(errors)
        candidates: list[tuple[str, str]] = []
        fixed = _fix_chars(wanted, self.rules.banned_chars)
        if fixed != wanted:
            candidates.append((fixed, "Dashes replaced with commas."))
        if bad:
            for base in (wanted, fixed):
                dropped = _drop_clauses(base, bad)
                if dropped:
                    names = ", ".join(f'"{x}"' for x in bad)
                    candidates.append((dropped, f"Without the part that adds {names}, which is not in this "
                                                f"line's master text or your approved skills."))
        candidates.append((b.final_text, "Your current wording; the change could not be made without adding "
                                         "something that is not in your master resume."))
        if b.original_text != b.final_text:
            candidates.append((b.original_text, "The master wording."))
        best: tuple[float, str, str] | None = None
        for text, note in candidates:
            if len(text.split()) < 3:
                continue
            errs, _ = self.text_issues(b, text)
            if errs:
                continue
            ratio = difflib.SequenceMatcher(None, wanted.lower(), text.lower()).ratio()
            if best is None or ratio > best[0]:
                best = (ratio, text, note)
        return (best[1], best[2]) if best else None

    def bullet(self, item_id: str) -> TailoredBullet | None:
        return next((b for b in self.t.bullets if b.source_id == item_id), None)

    def _refuse(self, op: EditOp, summary: str, reason: str, **kw) -> OpResult:
        return OpResult(op=op, ok=False, summary=summary, reason=reason, **kw)

    # ----- one op -----

    def check(self, op: EditOp) -> OpResult:
        """Check op against the current working copy, apply it there if it passes, and report."""
        fn = getattr(self, f"_op_{op.op}")
        res = fn(op)
        self._ranked = None
        return res

    def _op_set_bullet(self, op: EditOp) -> OpResult:
        b = self.bullet(op.id)
        text = clean_text(op.text)
        if b is None:
            return self._refuse(op, f"Reword {op.id}", "That line is not on this resume. Restore it first.")
        summary = f"Reword {self.where(op.id)}"
        if not text:
            return self._refuse(op, summary, "The new text is empty. Use Remove to take a line out.",
                                before=b.final_text)
        if text == b.final_text:
            return self._refuse(op, summary, "That is already the wording.", before=b.final_text, after=text)
        errors, warnings = self.text_issues(b, text)
        res = OpResult(op=op.model_copy(update={"text": text}), ok=not errors, summary=summary,
                       before=b.final_text, after=text, diff=word_diff(b.final_text, text),
                       issues=errors + warnings)
        if errors:
            res.reason = " ".join(i.message for i in errors)
            alt = self.closest_valid(b, text, errors)
            if alt is not None and alt[0] != b.final_text:
                res.alternative = EditOp(op="set_bullet", id=op.id, text=alt[0])
                res.alternative_note = alt[1]
                res.alternative_diff = word_diff(b.final_text, alt[0])
            elif alt is not None:
                res.alternative_note = alt[1]
            return res
        self._set_text(b, text, warnings)
        return res

    def _set_text(self, b: TailoredBullet, text: str, warnings: list[Issue]) -> None:
        b.final_text = text
        b.status = BulletStatus.original if text == b.original_text else BulletStatus.edited
        b.issues = warnings
        apply_bold([b], self.ranked(), self.lexicon, self.rules)
        if self.fitter is not None and self.fitter.applies(b.parent_id):
            fit = self.fitter.measure(b.final_text, kind_for(b.parent_id), b.bold_terms)
            b.lines, b.last_line = fit.lines, fit.last_fill
            b.issues = [i for i in b.issues if i.code not in LINE_CODES] + [
                i.model_copy(update={"severity": Severity.warning})
                for i in self.fitter.issues(b.final_text, kind_for(b.parent_id), b.source_id, b.bold_terms)]

    def _op_revert_bullet(self, op: EditOp) -> OpResult:
        b = self.bullet(op.id)
        if b is None:
            return self._refuse(op, f"Use the master wording for {op.id}", "That line is not on this resume.")
        summary = f"Use the master wording for {self.where(op.id)}"
        if b.final_text == b.original_text:
            return self._refuse(op, summary, "It already uses the master wording.", before=b.final_text)
        res = OpResult(op=op, ok=True, summary=summary, before=b.final_text, after=b.original_text,
                       diff=word_diff(b.final_text, b.original_text))
        _, warnings = self.text_issues(b, b.original_text)
        self._set_text(b, b.original_text, warnings)
        return res

    def _op_remove(self, op: EditOp) -> OpResult:
        t, item = self.t, op.id
        summary = f"Remove {self.where(item)}"
        if item in t.excluded_ids:
            return self._refuse(op, summary, "It is already removed.")
        if item in self.skills:
            if item not in t.skill_ids:
                return self._refuse(op, summary, "That skill is not on this resume.")
            t.skill_ids = [s for s in t.skill_ids if s != item]
            return OpResult(op=op, ok=True, summary=summary, before=self.skills[item].name)
        shown = ({b.source_id for b in t.bullets} | set(t.role_ids) | set(t.project_ids)
                 | {p.key for p in t.placed_skills})
        if item not in shown:
            return self._refuse(op, summary, "That is not on this resume.")
        before = self.bullet(item).final_text if self.bullet(item) else self.where(item)
        t.excluded_ids = [*t.excluded_ids, item]
        return OpResult(op=op, ok=True, summary=summary, before=before)

    def _op_restore(self, op: EditOp) -> OpResult:
        t, item = self.t, op.id
        summary = f"Restore {self.where(item)}"
        if item in t.excluded_ids:
            t.excluded_ids = [x for x in t.excluded_ids if x != item]
            b = self.bullet(item)
            return OpResult(op=op, ok=True, summary=summary, after=b.final_text if b else self.where(item))
        if item in self.skills:
            if item in t.skill_ids:
                return self._refuse(op, summary, "That skill is already on this resume.")
            self._add_master_skill(item)
            return OpResult(op=op, ok=True, summary=f"Add {self.where(item)}", after=self.skills[item].name)
        mb = self.master_bullets.get(item)
        if mb is None:
            return self._refuse(op, summary, "That is not in your master resume.")
        if self.bullet(item) is not None:
            return self._refuse(op, summary, "That line is already on this resume.")
        parent = self.parent_of[item]
        if parent != "summary" and parent not in (t.role_ids + t.project_ids + t.education_ids):
            return self._refuse(op, summary, f"{self.where(parent)} is not on this resume, so its lines "
                                             "cannot be added back.")
        order = list(self.master_bullets)
        new = TailoredBullet(source_id=item, parent_id=parent, original_text=mb.text, final_text=mb.text,
                             score=self.matcher.text_score(mb.text))
        # Insert after the last shown sibling that comes before it in the master.
        pos = len(t.bullets)
        sib = [i for i, b in enumerate(t.bullets) if b.parent_id == parent]
        if sib:
            before = [i for i in sib if order.index(t.bullets[i].source_id) < order.index(item)]
            pos = (before[-1] + 1) if before else sib[0]
        t.bullets.insert(pos, new)
        _, warnings = self.text_issues(new, mb.text)
        self._set_text(new, mb.text, warnings)
        return OpResult(op=op, ok=True, summary=f"Add back {self.where(item)}", after=mb.text)

    def _add_master_skill(self, sid: str) -> None:
        t, cat = self.t, self.skills[sid].category
        order = [s.source_id for s in self.master.skills]
        same = [i for i, x in enumerate(t.skill_ids) if x in self.skills and self.skills[x].category == cat]
        before = [i for i in same if order.index(t.skill_ids[i]) < order.index(sid)]
        pos = (before[-1] + 1) if before else (same[0] if same else len(t.skill_ids))
        t.skill_ids = t.skill_ids[:pos] + [sid] + t.skill_ids[pos:]
        if cat not in t.skill_category_order:
            master_order = list(self.master.order.skill_categories) or [s.category for s in self.master.skills]
            t.skill_category_order = [c for c in master_order if c in {*t.skill_category_order, cat}]

    def _op_move(self, op: EditOp) -> OpResult:
        t, item = self.t, op.id
        summary = f"Move {self.where(item)}"
        if op.to is None:
            return self._refuse(op, summary, "No position was given.")
        if item in self.skills and item in t.skill_ids:
            cat = self.skills[item].category
            idx = [i for i, x in enumerate(t.skill_ids) if x in self.skills and self.skills[x].category == cat]
            group = [t.skill_ids[i] for i in idx]
            group.remove(item)
            group.insert(max(0, min(op.to, len(group))), item)
            for i, x in zip(idx, group, strict=True):
                t.skill_ids[i] = x
            return OpResult(op=op, ok=True, summary=f"{summary} to place {min(op.to, len(group) - 1) + 1}")
        b = self.bullet(item)
        if b is None:
            return self._refuse(op, summary, "Only lines and master skills can be moved.")
        idx = [i for i, x in enumerate(t.bullets) if x.parent_id == b.parent_id]
        group = [t.bullets[i] for i in idx]
        old = group.index(b)
        to = max(0, min(op.to, len(group) - 1))
        if to == old:
            return self._refuse(op, summary, "It is already there.")
        group.insert(to, group.pop(old))
        for i, x in zip(idx, group, strict=True):
            t.bullets[i] = x
        return OpResult(op=op, ok=True, summary=f"{summary} to line {to + 1}", after=b.final_text)

    def _op_add_skill(self, op: EditOp) -> OpResult:
        name = clean_text(op.name)[:80]
        summary = f'Add "{name}" to the skills'
        if not name:
            return self._refuse(op, summary, "No skill name was given.")
        key = name.lower()
        canon = (self.lexicon.canonical(name) or "").lower()

        def same(*names: str) -> bool:
            return any(n and (n.lower() == key or (canon and (self.lexicon.canonical(n) or n).lower() == canon))
                       for n in names)

        for s in self.master.skills:
            if same(s.name, *s.aliases):
                if s.source_id in self.t.skill_ids:
                    return self._refuse(op, summary, f'"{s.name}" is already on the {s.category} line.')
                self._add_master_skill(s.source_id)
                return OpResult(op=op.model_copy(update={"name": s.name}), ok=True,
                                summary=f'Add "{s.name}" to the {s.category} line', after=s.name)
        k = next((k for k in self.known if same(k.name, *k.aliases)), None)
        if k is None:
            return self._refuse(op, summary, f'"{name}" is not in your master resume or on your Skills page. '
                                             "Add it on the Skills page with where you used it, then try again.")
        if not k.proven:
            return self._refuse(op, summary, f'"{k.name}" is on your Skills page but has no evidence yet. '
                                             "Link a job, project or certificate to it on the Skills page first.")
        if any(p.skill_id == k.id for p in self.t.placed_skills):
            p = next(p for p in self.t.placed_skills if p.skill_id == k.id)
            if p.key in self.t.excluded_ids:
                self.t.excluded_ids = [x for x in self.t.excluded_ids if x != p.key]
                return OpResult(op=op, ok=True, summary=f'Add "{p.name}" back to the {p.category} line',
                                after=p.name)
            return self._refuse(op, summary, f'"{k.name}" is already on the {p.category} line.')
        cats = {s.category for s in self.master.skills}
        cat = op.category if op.category in cats else skill_line_for(k.name, k.category, "tool", self.master)[0]
        self.t.placed_skills.append(PlacedSkill(skill_id=k.id, name=k.name, category=cat, term=None,
                                                suggested_by="you", reason="Added by you."))
        if cat not in self.t.skill_category_order:
            order = list(self.master.order.skill_categories) or [s.category for s in self.master.skills]
            self.t.skill_category_order = [c for c in order if c in {*self.t.skill_category_order, cat}]
        return OpResult(op=op.model_copy(update={"name": k.name, "category": cat}), ok=True,
                        summary=f'Add "{k.name}" to the {cat} line', after=k.name)

    # ----- many ops -----

    def check_all(self, ops: list[EditOp]) -> list[OpResult]:
        """Check ops in order; each sees the ones before it that passed."""
        return [self.check(op) for op in ops]

    def finish(self) -> TailoredResume:
        """The working copy with its audit checks brought up to date."""
        refresh_audit(self.t, self.master, self.settings, self.known, self.fitter)
        return self.t


def apply_ops(t: TailoredResume, master: MasterResume, settings: Settings, ops: list[EditOp],
              known: list[KnownSkill] | None = None) -> tuple[TailoredResume, list[OpResult]]:
    """Apply every op or none. Raises EditRefused with the results if any op fails."""
    ed = Editor(t, master, settings, known)
    results = ed.check_all(ops)
    if not results or any(not r.ok for r in results):
        raise EditRefused(results)
    return ed.finish(), results


def refresh_audit(t: TailoredResume, master: MasterResume, settings: Settings,
                  known: list[KnownSkill], fitter=None) -> None:
    """Bring the content checks up to date after edits."""
    from tailor.pipeline.run import line_fit_check

    a = t.audit_report
    edited = [b for b in t.bullets if b.status == BulletStatus.edited]
    approved = [p.name for p in t.placed_skills if p.suggested_by != "fill"]
    bad = [b.source_id for b in t.bullets
           if b.source_id not in t.excluded_ids
           and [i for i in validate_rewrite(b.original_text, b.final_text, approved, settings.lexicon(),
                                            settings.lint_rules(), b.source_id) if i.code not in STYLE_ONLY]]
    prev = next((c for c in a.checks if c.check == "facts_and_lint"), None)
    a.checks = [c for c in a.checks if c.check not in ("facts_and_lint", "no_orphan_skills", "bold_rules",
                                                         "line_fit")]
    detail = prev.detail if prev and not edited else (
        f"{len(edited)} line(s) edited by you; every line passes the fact and wording checks."
        if not bad else f"These lines add something not in the master or break a wording rule: {', '.join(bad)}")
    a.add("facts_and_lint", not bad, detail)
    proven = {k.id for k in known if k.proven and not k.on_master}
    if known:
        placed = [p for p in t.placed_skills if p.key not in t.excluded_ids]
        orphans = orphan_issues(master, t.skill_ids, placed, proven)
        a.add("no_orphan_skills", not orphans, "; ".join(i.message for i in orphans) or
              "Every skill is from your master skills lines or a proven skill on your Skills page.")
    rules = settings.lint_rules()
    over = [b.source_id for b in t.bullets if len(b.bold_terms) > rules.max_bold_per_bullet]
    a.add("bold_rules", not over, f"At most {rules.max_bold_per_bullet} terms bold per bullet.")
    if fitter is not None:
        a.add("line_fit", *line_fit_check(t, fitter))
