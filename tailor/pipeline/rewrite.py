"""Step 5 and 6: constrained rephrasing, checked by the validator.

The model receives bullet ids, the bullet text, and the JD terms that are
already in each bullet. It never sees the JD. It must return the same ids.
Each rewrite is checked in code; failures get one retry with the reasons, and
anything still failing falls back to the original text.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from tailor.llm.base import CachedLLM, LLMError
from tailor.models import BulletStatus, Issue, Severity, TailoredBullet
from tailor.pipeline.match import Matcher
from tailor.render.linefit import LineFitter, kind_for
from tailor.validate.bold import check_bold, choose_bold
from tailor.validate.facts import check_facts
from tailor.validate.lexicon import Lexicon
from tailor.validate.lint import LintRules, check_outcomes, check_repeats, first_verb, lint_bullet, lint_variety

PROMPT_VERSION = "rewrite-v6"
LINE_CODES = ("too_long", "widow")

SYSTEM_TEMPLATE = """You rephrase resume bullets. You never add information.

You get a JSON list of bullets, each with an "id", its "text", and "focus_terms"
(words already in that bullet that matter for the job). Some bullets also have
"may_name": skills your Skills records say this bullet's work used. You may name
those in that bullet only, where it reads true; never in another bullet. Return
every bullet with the same "id" and a rephrased "text".

Hard rules:
- Keep every fact exactly: every number, percentage, date, tool, product, and
  certification in the text must stay, with the same value.
- Add nothing: no new numbers, tools, skills, names, team sizes, or results
  (the only exception is a bullet's own "may_name" skills).
- Do not merge, split, drop, or invent bullets. Return exactly the ids you got.
- Substance first: lead with what was done and the tool or system it was done
  with. Move focus_terms toward the start where it reads naturally.
- Start each bullet with a specific past-tense action verb (Triaged, Configured,
  Wrote, Automated, Investigated). Never start with: {weak}. Do not start two
  bullets with the same verb. Avoid these verbs, already used elsewhere: {used_verbs}.
- Keep results only if the bullet already states them. Never add a result or
  benefit (no "ensuring ...", "improving ...", "resulting in ...") that is not there.
- Vary sentence shape; do not end several bullets with ", resulting in ...".
- Keep the length within 10 percent of the original, unless the bullet's
  "line_target" asks you to shorten or lengthen it; then follow line_target.
- When lengthening, only spell out details already in the bullet (for example
  name a tool or system it already mentions more fully). Never add new facts, and
  never repeat a word group already in the bullet to make it longer.
- When shortening, cut filler words ("in order to", "various", "successfully"),
  never the words that say what something is or does ("concurrent socket
  connections" stays whole), and keep articles ("Built a scanner").
- The verb must fit its object: "Ran a SWOT analysis", not "Assessed SWOT analysis".
- Keep the grammar parallel: "Configured X and monitored Y" or "Configured X,
  monitoring Y", never "Configured X, and monitoring Y".
- No em dashes or en dashes. Use commas or semicolons.
- Never use: {banned}.

Return JSON only: {{"bullets": [{{"id": "...", "text": "..."}}]}}"""

RETRY_NOTE = """Some rewrites broke the rules. Fix only these bullets and return them in the
same JSON format. The problems are listed with each one. Length problems give a
measured target in characters: meet it while keeping every fact."""


@dataclass
class RewriteOutcome:
    bullets: list[TailoredBullet]
    llm_calls: int = 0
    retried: list[str] = field(default_factory=list)
    fell_back: list[str] = field(default_factory=list)
    id_mismatch: bool = False
    errors: list[str] = field(default_factory=list)


def _system(rules: LintRules, used_verbs: list[str]) -> str:
    banned = sorted(set(rules.banned_phrases + rules.buzzwords))
    weak = ", ".join(w for w in rules.weak_verbs if len(w) > 2) or "none"
    return SYSTEM_TEMPLATE.format(used_verbs=", ".join(used_verbs) or "none", banned=", ".join(banned), weak=weak)


def _ask(llm: CachedLLM, system: str, payload: dict) -> dict[str, str]:
    raw = llm.ask_json("rewrite", PROMPT_VERSION, [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ])
    items = raw.get("bullets") if isinstance(raw, dict) else raw
    out: dict[str, str] = {}
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict) and isinstance(it.get("id"), str) and isinstance(it.get("text"), str):
                out[it["id"]] = " ".join(it["text"].split())
    return out


def validate_rewrite(original: str, rewrite: str, approved: list[str], lexicon: Lexicon,
                     rules: LintRules, bullet_id: str) -> list[Issue]:
    return (check_facts(original, rewrite, approved, lexicon, bullet_id) + lint_bullet(rewrite, rules, bullet_id)
            + check_outcomes(original, rewrite, rules, bullet_id) + check_repeats(original, rewrite, bullet_id))


def rewrite_bullets(
    bullets: list[TailoredBullet],
    llm: CachedLLM,
    matcher: Matcher,
    lexicon: Lexicon,
    rules: LintRules,
    *,
    approved_for_bullets: list[str],
    approved_by_bullet: dict[str, list[str]] | None = None,
    bold_terms: list[str],
    rewrite_ids: set[str] | None = None,
    fitter: LineFitter | None = None,
    max_bold: int = 2,
) -> RewriteOutcome:
    """Rewrite the bullets whose ids are in rewrite_ids (default: role and project bullets)."""
    calls_before = llm.calls
    by_bullet = approved_by_bullet or {}

    def approved(sid: str) -> list[str]:
        return approved_for_bullets + by_bullet.get(sid, [])

    def focus(text: str, sid: str) -> list[str]:
        terms = [matcher.shown_as(r, text) for r in matcher.text_hits(text)]
        return list(dict.fromkeys(terms + by_bullet.get(sid, [])))
    work = [b.model_copy(deep=True) for b in bullets]
    targets = [b for b in work if (rewrite_ids is None and b.parent_id != "summary"
                                   and not b.parent_id.startswith("edu."))
               or (rewrite_ids is not None and b.source_id in rewrite_ids)]
    outcome = RewriteOutcome(bullets=work)
    if not targets:
        return outcome
    by_id = {b.source_id: b for b in targets}

    def line_issues(sid: str, text: str) -> list[Issue]:
        if fitter is None or not fitter.applies(by_id[sid].parent_id):
            return []
        bold = choose_bold(text, bold_terms, max_bold, lexicon)
        return fitter.issues(text, kind_for(by_id[sid].parent_id), sid, bold)

    def item(b: TailoredBullet) -> dict:
        out = {"id": b.source_id, "text": b.original_text, "focus_terms": focus(b.original_text, b.source_id)}
        if by_bullet.get(b.source_id):
            out["may_name"] = by_bullet[b.source_id]
        target = line_issues(b.source_id, b.original_text)
        if target:  # the master text itself is too long or leaves a short last line
            out["line_target"] = target[0].message
        return out

    payload = {"bullets": [item(b) for b in targets]}
    others = [first_verb(b.original_text) for b in work if b.source_id not in by_id]
    system = _system(rules, sorted({v for v in others if v}))

    try:
        candidates = _ask(llm, system, payload)
    except LLMError as e:
        outcome.errors.append(str(e))
        candidates = {}

    if set(candidates) != set(by_id):
        outcome.id_mismatch = True

    def check_all(cands: dict[str, str]) -> dict[str, list[Issue]]:
        problems: dict[str, list[Issue]] = {}
        for sid, b in by_id.items():
            text = cands.get(sid)
            if text is None:
                problems[sid] = [Issue(bullet_id=sid, code="missing_id",
                                       message="The model did not return this bullet.")]
                continue
            errs = [i for i in validate_rewrite(b.original_text, text, approved(sid),
                                                lexicon, rules, sid) if i.severity == Severity.error]
            errs += line_issues(sid, text)
            if errs:
                problems[sid] = errs
        # Verb variety across the whole resume, using the text each bullet would have.
        groups: dict[str, list[tuple[str, str]]] = {}
        for b in work:
            text = cands.get(b.source_id, b.original_text) if b.source_id not in problems else b.original_text
            groups.setdefault(b.parent_id, []).append((b.source_id, text))
        for issue in lint_variety(groups, rules):
            if issue.bullet_id in by_id and issue.bullet_id not in problems and issue.severity == Severity.error:
                problems.setdefault(issue.bullet_id, []).append(issue)
        return problems

    problems = check_all(candidates)
    # Every version that passed the fact and writing checks, so the closest one to
    # the line rules can be kept if none meets them.
    valid: dict[str, list[str]] = {sid: [] for sid in by_id}

    def remember(cands: dict[str, str], probs: dict[str, list[Issue]]) -> None:
        for sid, text in cands.items():
            if sid in valid and all(i.code in LINE_CODES for i in probs.get(sid, [])):
                valid[sid].append(text)

    remember(candidates, problems)

    def retry(ids: list[str], cands: dict[str, str]) -> dict[str, str]:
        retry_payload = {"bullets": [
            {"id": sid, "text": by_id[sid].original_text,
             "focus_terms": focus(by_id[sid].original_text, sid),
             "problems_with_your_last_version": [i.message for i in problems[sid]],
             "your_last_version": cands.get(sid)}
            for sid in ids
        ]}
        try:
            fixed = _ask(llm, system + "\n\n" + RETRY_NOTE, retry_payload)
        except LLMError as e:
            outcome.errors.append(str(e))
            fixed = {}
        return {**cands, **{k: v for k, v in fixed.items() if k in ids}}

    if problems and candidates:
        outcome.retried = sorted(problems)
        candidates = retry(outcome.retried, candidates)
        problems = check_all(candidates)
        remember(candidates, problems)
        # One more pass only for bullets whose facts are fine but whose length is not.
        length_only = sorted(sid for sid, p in problems.items()
                             if sid in candidates and all(i.code in LINE_CODES for i in p))
        if length_only:
            candidates = retry(length_only, candidates)
            problems = check_all(candidates)
            remember(candidates, problems)

    for sid, b in by_id.items():
        if sid in problems and fitter is not None and valid[sid] \
                and all(i.code in LINE_CODES for i in problems[sid]):
            # Facts and writing are fine; only the length rule fails. Keep the version
            # closest to the rule (the master text counts too) and flag it.
            kind = kind_for(b.parent_id)
            # The master text competes only if it passes the writing checks too (no "Utilized ...").
            master_ok = not [i for i in validate_rewrite(b.original_text, b.original_text, approved(sid),
                                                         lexicon, rules, sid) if i.severity == Severity.error]
            options = valid[sid] + ([b.original_text] if master_ok else [])
            best = min(options, key=lambda x: (fitter.badness(x, kind), x != b.original_text))
            b.final_text = best
            b.status = BulletStatus.original if best == b.original_text else BulletStatus.rewritten
            b.issues = [i.model_copy(update={"severity": Severity.warning})
                        for i in line_issues(sid, best)]
            continue
        if sid in problems or sid not in candidates:
            b.final_text = b.original_text
            b.status = BulletStatus.fallback
            b.issues = [i.model_copy(update={"severity": Severity.warning}) for i in problems.get(sid, [])
                        if i.code not in LINE_CODES]
            b.issues += [i.model_copy(update={"severity": Severity.warning})
                         for i in line_issues(sid, b.original_text)]
            outcome.fell_back.append(sid)
        elif candidates[sid] == b.original_text:
            b.status = BulletStatus.original
        else:
            b.final_text = candidates[sid]
            b.status = BulletStatus.rewritten

    apply_bold(work, bold_terms, lexicon, rules)
    outcome.llm_calls = llm.calls - calls_before
    return outcome


def apply_bold(bullets: list[TailoredBullet], ranked_terms: list[str], lexicon: Lexicon, rules: LintRules) -> None:
    for b in bullets:
        if b.parent_id == "summary":
            b.bold_terms = []
            continue
        b.bold_terms = choose_bold(b.final_text, ranked_terms, rules.max_bold_per_bullet, lexicon)
        # Belt and braces: the chooser only picks allowed terms, but check anyway.
        bad = check_bold(b.final_text, b.bold_terms, ranked_terms, rules.max_bold_per_bullet, lexicon, b.source_id)
        if bad:
            b.bold_terms = []
            b.issues.extend(i.model_copy(update={"severity": Severity.warning}) for i in bad)


def recheck_edit(b: TailoredBullet, new_text: str, approved: list[str], lexicon: Lexicon,
                 rules: LintRules) -> TailoredBullet:
    """A hand edit from the Review screen. It is kept, with any issues shown as warnings."""
    out = b.model_copy(deep=True)
    out.final_text = " ".join(new_text.split())
    out.status = BulletStatus.edited if out.final_text != b.original_text else BulletStatus.original
    issues = validate_rewrite(b.original_text, out.final_text, approved, lexicon, rules, b.source_id)
    out.issues = [i.model_copy(update={"severity": Severity.warning}) for i in issues]
    return out
