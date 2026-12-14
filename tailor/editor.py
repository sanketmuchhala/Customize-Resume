"""Allowlisted edits, validated proposals, and versioned resume updates."""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from tailor.config import Settings
from tailor.db.versions import VersionStore
from tailor.llm.base import CachedLLM
from tailor.models import BulletStatus, Issue, MasterResume, TailoredBullet, TailoredResume
from tailor.pipeline.rewrite import validate_rewrite
from tailor.render.fit import export, export_basename
from tailor.render.lines import LineMetricsError, measure_bullet
from tailor.store import Store

PROMPT_VERSION = "structured-edit-v1"
CHAT_SYSTEM = """Turn a resume edit request into structured operations.

Use only supplied source_id values. Never invent facts, skills, bullets, or outcomes.
Allowed operations:
- replace_bullet: replace a bullet with another master bullet from the same parent.
  Fields: op, source_id, replacement_source_id.
- rewrite_bullet: rewrite text while preserving every source fact.
  Fields: op, source_id, text.
- reorder_skill: move a skill within its category. Fields: op, source_id, position (1-based).
- set_skill_line: set the exact existing skill ids for a category. Fields: op, category, skill_ids.
- remove_bullet: leave a bullet out of this version. Fields: op, source_id.
- restore_bullet: put back a bullet that was left out. Fields: op, source_id.
Return JSON only: {"operations": [...]}.
"""


class EditOperation(BaseModel):
    op: Literal["replace_bullet", "rewrite_bullet", "reorder_skill", "set_skill_line",
                "remove_bullet", "restore_bullet"]
    source_id: str = ""
    replacement_source_id: str = ""
    text: str = Field(default="", max_length=1000)
    category: str = ""
    skill_ids: list[str] = []
    position: int | None = Field(default=None, ge=1)


class EditError(RuntimeError):
    pass


def _parent_map(master: MasterResume) -> dict[str, str]:
    result = {}
    for parent, bullets in ([(r.source_id, r.bullets) for r in master.roles]
                            + [(p.source_id, p.bullets) for p in master.projects]
                            + [(e.source_id, e.details) for e in master.education]):
        for bullet in bullets:
            result[bullet.source_id] = parent
    return result


def apply_operations(tailored: TailoredResume, master: MasterResume, settings: Settings,
                     operations: list[EditOperation]) -> TailoredResume:
    candidate = tailored.model_copy(deep=True)
    parents = _parent_map(master)
    for operation in operations:
        if operation.op in {"remove_bullet", "restore_bullet"}:
            target = next((b for b in candidate.bullets if b.source_id == operation.source_id), None)
            if target is None:
                raise EditError(f'Bullet "{operation.source_id}" is not in this version.')
            if operation.op == "remove_bullet":
                if operation.source_id not in candidate.dropped_ids:
                    candidate.dropped_ids = candidate.dropped_ids + [operation.source_id]
                candidate.pinned_ids = [i for i in candidate.pinned_ids if i != operation.source_id]
                removed = set(candidate.dropped_ids) | set(candidate.policy_dropped_ids)
                siblings = [b for b in candidate.bullets
                            if b.parent_id == target.parent_id and b.source_id not in removed]
                if not siblings and target.parent_id in candidate.project_ids \
                        and target.parent_id not in candidate.dropped_ids:
                    candidate.dropped_ids = candidate.dropped_ids + [target.parent_id]
            else:
                back = {operation.source_id, target.parent_id}
                candidate.dropped_ids = [i for i in candidate.dropped_ids if i not in back]
                candidate.policy_dropped_ids = [i for i in candidate.policy_dropped_ids if i not in back]
                if operation.source_id not in candidate.pinned_ids:
                    candidate.pinned_ids = candidate.pinned_ids + [operation.source_id]
            continue
        if operation.op in {"replace_bullet", "rewrite_bullet"}:
            index = next((i for i, b in enumerate(candidate.bullets) if b.source_id == operation.source_id), None)
            if index is None:
                raise EditError(f'Bullet "{operation.source_id}" is not in this version.')
            target = candidate.bullets[index]
            if operation.op == "replace_bullet":
                replacement = master.all_bullets().get(operation.replacement_source_id)
                if replacement is None:
                    raise EditError("Replacement bullet is not in the master resume.")
                if parents.get(replacement.source_id) != target.parent_id:
                    raise EditError("A replacement must come from the same role or project.")
                live = {b.source_id for b in candidate.bullets if b.source_id != target.source_id}
                if replacement.source_id in live:
                    raise EditError("That bullet is already used in this version.")
                candidate.bullets[index] = TailoredBullet(
                    source_id=replacement.source_id, parent_id=target.parent_id,
                    original_text=replacement.text, final_text=replacement.text, score=target.score,
                    impact_score=target.impact_score, bold_terms=replacement.bold)
                candidate.policy_dropped_ids = [i for i in candidate.policy_dropped_ids
                                                if i not in {target.source_id, replacement.source_id}]
                candidate.dropped_ids = [i for i in candidate.dropped_ids
                                         if i not in {target.source_id, replacement.source_id}]
            else:
                text = " ".join(operation.text.split())
                issues = validate_rewrite(target.original_text, text, [], settings.lexicon(),
                                          settings.lint_rules(), target.source_id)
                if target.parent_id != "summary":
                    try:
                        # An edit may not make a bullet longer than one line, or than it already was.
                        now = measure_bullet(target, master.layout).estimated_lines
                        lines = measure_bullet(target.model_copy(update={"final_text": text}),
                                               master.layout).estimated_lines
                        if lines > max(1, now):
                            issues.append(Issue(code="line_length", message=(
                                f"The edit runs to {lines} lines; keep it to {max(1, now)}.")))
                    except LineMetricsError as e:
                        issues.append(Issue(code="font_missing", message=str(e)))
                if issues:
                    raise EditError(" ".join(issue.message for issue in issues))
                target.final_text = text
                target.status = BulletStatus.edited if text != target.original_text else BulletStatus.original
                target.issues = []
        elif operation.op == "reorder_skill":
            ids = list(candidate.skill_ids)
            if operation.source_id not in ids or operation.position is None:
                raise EditError("Skill or target position is invalid.")
            all_skills = {s.source_id: s for s in [*master.skills, *candidate.database_skills]}
            category = all_skills[operation.source_id].category
            same_category = [sid for sid in ids if all_skills[sid].category == category]
            if operation.position > len(same_category):
                raise EditError("Skill position is outside this category.")
            ids.remove(operation.source_id)
            remaining = [sid for sid in ids if all_skills[sid].category == category]
            insert_at = ids.index(remaining[operation.position - 1]) if operation.position <= len(remaining) \
                else (ids.index(remaining[-1]) + 1 if remaining else 0)
            ids.insert(insert_at, operation.source_id)
            candidate.skill_ids = ids
        else:
            available = {s.source_id: s for s in [*master.skills, *candidate.database_skills]}
            if set(operation.skill_ids) - set(available):
                raise EditError("A skill line contains an unknown or unproven skill.")
            if any(available[sid].category != operation.category for sid in operation.skill_ids):
                raise EditError("Every skill must already belong to the selected category.")
            candidate.skill_ids = [sid for sid in candidate.skill_ids
                                   if available[sid].category != operation.category] + operation.skill_ids
            if operation.category not in candidate.skill_category_order:
                candidate.skill_category_order.append(operation.category)
    return candidate


# Writing-style checks warn on an edit but never block it: a master resume's own text
# (its en dashes, a soft opening verb, a two-line bullet) would otherwise block every edit.
STYLE_CHECKS = ("no_em_dashes", "writing_quality", "one_line_bullets", "bold_database_only",
                "role_bullet_counts")


def _issues(tailored: TailoredResume) -> list[dict]:
    """Failed checks that block applying a version."""
    return [{"check": check.check, "detail": check.detail}
            for check in tailored.audit_report.checks if not check.passed and check.check not in STYLE_CHECKS]


def _warnings(tailored: TailoredResume, before: TailoredResume | None = None) -> list[dict]:
    """Failed style checks, leaving out any the current version already had word for word."""
    known = {(c.check, c.detail) for c in before.audit_report.checks if not c.passed} if before else set()
    return [{"check": check.check, "detail": check.detail}
            for check in tailored.audit_report.checks
            if not check.passed and check.check in STYLE_CHECKS and (check.check, check.detail) not in known]


def diff_operations(before: TailoredResume, after: TailoredResume,
                    operations: list[EditOperation]) -> list[dict]:
    old = {b.source_id: b.final_text for b in before.bullets}
    new = {b.source_id: b.final_text for b in after.bullets}
    result = []
    gone_before = set(before.dropped_ids) | set(before.policy_dropped_ids)
    gone_after = set(after.dropped_ids) | set(after.policy_dropped_ids)
    for operation in operations:
        sid = operation.replacement_source_id if operation.op == "replace_bullet" else operation.source_id
        if operation.op in {"remove_bullet", "restore_bullet"}:
            result.append({"operation": operation.op,
                           "before": "" if sid in gone_before else old.get(sid, ""),
                           "after": "" if sid in gone_after else new.get(sid, "")})
            continue
        result.append({
            "operation": operation.op,
            "before": old.get(operation.source_id, ""),
            "after": new.get(sid, after.skill_ids if operation.op in {"reorder_skill", "set_skill_line"} else ""),
        })
    return result


class VersionedEditor:
    def __init__(self, settings: Settings, store: Store, versions: VersionStore):
        self.settings = settings
        self.store = store
        self.versions = versions

    def _evaluate(self, run_id: str, candidate: TailoredResume, master: MasterResume,
                  operations: list[EditOperation]) -> dict:
        directory = self.store.find_run(run_id) / "proposals" / uuid.uuid4().hex
        issues: list[dict] = []
        warnings: list[dict] = []
        current = self.store.load_run(run_id)[0]
        try:
            result = export(candidate, master, self.settings, directory, basename="proposal")
            issues.extend(_issues(candidate))
            warnings = _warnings(candidate, current)
            pages = result.pages
        except Exception as e:
            issues.append({"check": "render", "detail": str(e)})
            pages = None
        proposal = self.versions.create_proposal(
            run_id, [op.model_dump() for op in operations], candidate, master, str(directory),
            not issues, issues)
        return {
            "token": proposal.token, "valid": proposal.valid, "issues": proposal.issues,
            "warnings": warnings, "operations": proposal.operations,
            "diff": diff_operations(current, candidate, operations),
            "pages": pages, "preview": f"/api/proposals/{proposal.token}/preview/1.png" if pages else None,
        }

    def _baseline(self, run_id: str, tailored: TailoredResume, master: MasterResume) -> dict:
        """The current version as a proposal, reusing its exported files instead of rendering again."""
        run_directory = self.store.find_run(run_id)
        files = {suffix: sorted(run_directory.glob(f"*{suffix}")) for suffix in (".docx", ".pdf")}
        if not files[".docx"]:
            return self._evaluate(run_id, tailored, master, [])
        directory = run_directory / "proposals" / uuid.uuid4().hex
        directory.mkdir(parents=True)
        for suffix, found in files.items():
            if found:
                shutil.copyfile(found[0], directory / f"proposal{suffix}")
        issues = _issues(tailored)
        proposal = self.versions.create_proposal(run_id, [], tailored, master, str(directory), not issues, issues)
        return {"token": proposal.token, "valid": proposal.valid}

    def propose(self, run_id: str, operations: list[EditOperation]) -> dict:
        tailored, master, _ = self.store.load_run(run_id)
        self.versions.ensure_initial(self.store, run_id)
        try:
            candidate = apply_operations(tailored, master, self.settings, operations)
        except EditError as e:
            baseline = self._baseline(run_id, tailored, master)
            result = {"token": None, "valid": False, "issues": [{"check": "edit", "detail": str(e)}],
                      "operations": [op.model_dump() for op in operations], "diff": [],
                      "pages": None, "preview": None}
            if baseline["valid"]:
                result["alternative"] = {"token": baseline["token"], "label": "Keep the last valid version",
                                         "valid": True}
            return result
        result = self._evaluate(run_id, candidate, master, operations)
        if not result["valid"]:
            alternative = self._baseline(run_id, tailored, master)
            result["alternative"] = {
                "token": alternative["token"], "label": "Keep the last valid version",
                "valid": alternative["valid"],
            }
        return result

    def chat(self, run_id: str, message: str, llm: CachedLLM) -> dict:
        tailored, master, _ = self.store.load_run(run_id)
        payload = {
            "request": message,
            "current_bullets": [{"source_id": b.source_id, "parent_id": b.parent_id,
                                 "original_text": b.original_text, "final_text": b.final_text}
                                for b in tailored.bullets],
            "master_bullets": [{"source_id": b.source_id, "text": b.text} for b in master.all_bullets().values()],
            "skills": [{"source_id": s.source_id, "name": s.name, "category": s.category}
                       for s in [*master.skills, *tailored.database_skills]],
        }
        raw = llm.ask_json("structured-edit", PROMPT_VERSION, [
            {"role": "system", "content": CHAT_SYSTEM},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ])
        try:
            operations = [EditOperation.model_validate(item) for item in raw.get("operations", [])]
        except ValueError as e:
            raise EditError(f"The model returned invalid edit operations: {e}") from e
        if not operations:
            raise EditError("No valid edit operation was produced. Name a bullet or skill line to change.")
        result = self.propose(run_id, operations)
        result["message"] = "Review the diff, then apply it when you are ready." if result["valid"] \
            else "This edit breaks a validation rule. Review the reason or keep the last valid version."
        return result

    def apply(self, token: str) -> tuple[TailoredResume, MasterResume, int, Path]:
        proposal = self.versions.proposal(token)
        if not proposal.valid:
            raise EditError("This proposal failed validation and cannot be applied.")
        candidate = TailoredResume.model_validate(proposal.candidate)
        master = MasterResume.model_validate(proposal.master)
        job = self.versions.database.sessions()
        try:
            from sqlalchemy import select

            from tailor.db.database import JobRecord
            job_record = job.scalar(select(JobRecord).where(JobRecord.id == proposal.job_id))
            run_id = job_record.run_id
        finally:
            job.close()
        next_version = max((record.version for record in self.versions.list(run_id)), default=0) + 1
        directory = self.store.find_run(run_id) / "versions" / str(next_version)
        rendered = Path(proposal.directory)
        if (rendered / "proposal.docx").exists():
            # The proposal was rendered and checked already; reuse it rather than start LibreOffice again.
            directory.mkdir(parents=True, exist_ok=True)
            for suffix in (".docx", ".pdf"):
                if (rendered / f"proposal{suffix}").exists():
                    shutil.copyfile(rendered / f"proposal{suffix}", directory / f"resume{suffix}")
        else:
            export(candidate, master, self.settings, directory, basename="resume")
        version = self.versions.create(run_id, candidate, master, proposal.operations)
        run_directory = self.store.find_run(run_id)
        basename = export_basename(master, candidate)
        for suffix in (".docx", ".pdf"):
            source = directory / f"resume{suffix}"
            if source.exists():
                shutil.copyfile(source, run_directory / f"{basename}{suffix}")
        self.store.save_run(candidate)
        return candidate, master, version.version, directory
