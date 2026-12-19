"""The public artifact-only audit entry point."""

from __future__ import annotations

from pathlib import Path

from .checks import shared_checks
from .models import ATSAuditReport, AuditFinding, Extraction
from .rubric import load_rubric


def _report(extraction: Extraction, findings: list[AuditFinding]) -> ATSAuditReport:
    status = "fail" if any(f.severity == "fail" for f in findings) else "warn" if findings else "pass"
    return ATSAuditReport(status, findings, extraction.raw_text, extraction.spatial_text,
                          extraction.flow_text, extraction.metadata)


def audit_resume_file(path: Path, rubric_path: Path | None = None) -> ATSAuditReport:
    """Audit a PDF/DOCX without a JD, LLM, network request, or file mutation.

    Artifact read/parse errors become structured failures. Invalid rubric files
    and missing runtime dependencies raise their normal configuration/import
    exceptions, rather than mislabeling an environment problem as a bad resume.
    Oversized files are rejected before parsing. No OCR or DOCX renderer runs.
    """
    path = Path(path)
    rubric = load_rubric(rubric_path)
    config = rubric["layer_c"]
    extraction = Extraction(metadata={"rubric_schema_version": rubric["schema_version"]})
    findings = []
    try:
        size = path.stat().st_size
        if not path.is_file():
            raise OSError("Not a regular file")
    except OSError as exc:
        findings.append(AuditFinding(
            "file_readable", "fail", "Cannot read resume file", f"File access failed ({type(exc).__name__}).",
            "Choose an existing readable PDF or DOCX file.",
        ))
        return _report(extraction, findings)
    extraction.metadata["file_size_bytes"] = size
    limit = config["max_file_size_mb"] * 1_000_000
    if size > limit:
        findings.append(AuditFinding(
            "file_size_limit", "fail", "File exceeds configured size limit",
            f"{size:,} bytes exceeds {config['max_file_size_mb']:g} MB ({int(limit):,} bytes). Parsing was skipped.",
            "Remove unnecessary images or export a smaller text-based file without losing selectable content.",
        ))
        return _report(extraction, findings)
    extension = path.suffix.casefold()
    if extension not in {".pdf", ".docx"}:
        findings.append(AuditFinding(
            "file_type", "fail", "Unsupported resume format", f"Unsupported extension: {extension or '(none)' }.",
            "Choose a PDF or DOCX file.",
        ))
        return _report(extraction, findings)

    try:
        if extension == ".pdf":
            from .pdf import extract_pdf

            extracted = extract_pdf(path, config)
        else:
            from .docx import extract_docx

            extracted = extract_docx(path, config)
    except ImportError:
        raise
    except Exception as exc:
        # Parsers expose many library-specific malformed/encrypted-file errors.
        findings.append(AuditFinding(
            "extraction_error", "fail", "Resume could not be parsed",
            f"{extension[1:].upper()} extraction failed ({type(exc).__name__}).",
            "Export an unencrypted, valid text-based PDF or DOCX and retry.",
        ))
        return _report(extraction, findings)
    extracted.metadata.update(extraction.metadata)
    findings.extend(extracted.findings)
    findings.extend(shared_checks(extracted, config, is_pdf=extension == ".pdf"))
    return _report(extracted, findings)
