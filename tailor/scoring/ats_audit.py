"""Layer C for a run: Codex's artifact audit (tailor.ats_audit) applied to the exported files.

The parsing and checks live in tailor/ats_audit; this module only finds a run's
exported PDF and .docx, audits each with audit_resume_file, and caches the result
by file modification time. Pass/Warn/Fail findings plus raw extracted text; no
percentage. No JD, model call or network is involved.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from tailor.ats_audit import ATSAuditReport, AuditFinding, audit_resume_file


@dataclass
class RunAudit:
    """One report per exported format, keyed "pdf" / "docx"."""

    reports: dict[str, ATSAuditReport] = field(default_factory=dict)

    @property
    def overall_status(self) -> str:
        statuses = {r.overall_status for r in self.reports.values()}
        return "fail" if "fail" in statuses else "warn" if "warn" in statuses else "pass"

    def scrambled(self, fmt: str) -> bool:
        """True when extraction actually loses or reorders text, not just when columns exist.

        Uses the column evidence tailor.ats_audit records per PDF page: words missing
        from the stream or flow passes, or a flow order that differs from the visual
        order with row-wise right-to-left jumps (lines read across columns). A
        column-major sidebar, or right-aligned dates on one-column rows, is a warning
        only. For .docx, layout tables or textboxes count (XML order is all an ATS gets).
        """
        report = self.reports.get(fmt)
        if report is None or not any(f.check_id == "column_order_integrity" for f in report.findings):
            return False
        if fmt == "docx":
            return bool(report.metadata.get("table_count") or report.metadata.get("textbox_count"))
        return any(p["missing_from_flow"] >= 3 or p["missing_from_stream"] >= 3
                   or (p["order_differs"] and p["row_jumps"] > 0)
                   for p in report.metadata.get("column_order", []))

    def findings(self) -> list[tuple[str, AuditFinding]]:
        return [(fmt, f) for fmt, r in self.reports.items() for f in r.findings]

    def to_dict(self) -> dict:
        return {"overall_status": self.overall_status,
                "reports": {fmt: r.to_dict() for fmt, r in self.reports.items()}}


def run_files(run_dir: Path) -> tuple[Path | None, Path | None]:
    """The newest exported PDF and .docx in a run folder (either may be missing)."""
    def newest(pattern: str) -> Path | None:
        files = sorted(Path(run_dir).glob(pattern), key=lambda p: p.stat().st_mtime)
        return files[-1] if files else None
    return newest("*.pdf"), newest("*.docx")


def audit_files(pdf: Path | None = None, docx: Path | None = None,
                rubric_path: Path | None = None) -> RunAudit:
    out = RunAudit()
    if pdf is not None:
        out.reports["pdf"] = audit_resume_file(pdf, rubric_path)
    if docx is not None:
        out.reports["docx"] = audit_resume_file(docx, rubric_path)
    return out


_cache: dict[tuple, RunAudit] = {}


def audit_run_dir(run_dir: Path, rubric_path: Path | None = None) -> RunAudit | None:
    """Audit a run's exported files, or None when nothing has been exported yet."""
    pdf, docx = run_files(run_dir)
    if pdf is None and docx is None:
        return None
    rubric_mtime = Path(rubric_path).stat().st_mtime_ns if rubric_path else None
    key = tuple((str(p), p.stat().st_mtime_ns) for p in (pdf, docx) if p) + (rubric_mtime,)
    if key not in _cache:
        _cache.clear()
        _cache[key] = audit_files(pdf, docx, rubric_path)
    return _cache[key]
