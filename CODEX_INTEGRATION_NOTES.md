# ATS audit integration handoff

Worktree: `/private/tmp/customize-resume-ats-audit-20261219`

Branch: `codex/ats-audit` (base `d3817c1`)

Only ownership-approved paths were changed. The design reference was read from
the primary checkout's `docs/next-phase-blueprint.md`; that document, existing
application code, manifests, lockfiles, `legacy/`, and databases were not edited.

## Files

- `config/rubric.yaml`: transparent, editable Layer A/B/C heuristic defaults,
  seniority profiles, deterministic lists, aliases, and date expressions.
- `tailor/ats_audit/`: standalone audit, result dataclasses, rubric validation,
  skill normalization, shared checks, DOCX XML inspection, PDF extraction.
- `tests/ats_audit/`: synthetic fixture builders and targeted pytest coverage.
  PDF fixtures contain a generated embedded TrueType font and Unicode map;
  they require no personal resume, system font, LibreOffice, or ReportLab.

## Exact interface

```python
from pathlib import Path
from tailor.ats_audit import ATSAuditReport, AuditFinding, audit_resume_file

report: ATSAuditReport = audit_resume_file(
    Path("resume.pdf"),  # .pdf or .docx; suffix is case-insensitive
    rubric_path=Path("config/rubric.yaml"),  # optional in a source checkout
)
payload = report.to_dict()  # JSON-compatible; findings become dictionaries
```

`AuditFinding(check_id, severity, title, detail, fix_hint)` uses severity `warn`
or `fail`. `ATSAuditReport` contains:

- `overall_status`: `pass`, `warn`, or `fail`; any failure wins over warnings.
- `findings`: list of structured findings; an empty list means local checks passed.
- `raw_extracted_text`: PDF stream encounter order via pdfminer with layout
  regrouping disabled, or DOCX XML leaf order plus distinct header/footer parts.
- `spatial_extracted_text`, `text_flow_extracted_text`: separate pdfplumber
  `extract_words()` and `extract_words(use_text_flow=True)` passes; empty for DOCX.
- `metadata`: artifact size, extractor/layout assumptions, and format-specific
  page/container/font details. DOCX lists unsupported implicit pagination checks.

No JD, LLM, network, database, app imports, or file writes are involved in audit
execution. Layer A/B are configuration only; this module implements Layer C.
It also exports `load_rubric(path=None)` and `normalize_skill(value, rubric=None)`.

Artifact errors return structured failures (`file_readable`, `file_type`,
`extraction_error`). Oversized files fail `file_size_limit` before parsing.
Invalid/missing rubric configuration and missing dependencies raise normal
configuration/import exceptions; callers should distinguish these from a resume
failure. Do not present the status as certification by any commercial ATS.

## Dependencies for the integrating agent

Add runtime packages **`pdfminer.six`, `pdfplumber`, and `PyYAML`** to the project
manifest/lockfile in your integration change. These were missing from the existing
venv. `python-docx==1.2.0` is already installed and declared. Test fixtures use
already-declared `pypdf==7.3.1` and `fonttools==4.69.1`; no ReportLab dependency.

The attempted temporary-env installation could not resolve PyPI from this
sandbox. A cached PyYAML 6.0.4 archive was readable and was added only to the
test process's `PYTHONPATH`; the project venv and lockfile remain unchanged.
pdfminer/pdfplumber were unavailable locally, so their integration tests skip
explicitly rather than substituting a different parser or claiming coverage.

Default rubric discovery is relative to the source package, independent of cwd.
The current wheel configuration includes only `tailor/`, not root `config/`:
deploy `config/rubric.yaml` separately and pass `rubric_path`, or add packaging
support during integration. This handoff does not change build configuration.

## Validation

- Scoped pytest run: **59 passed, 13 skipped, 0 failed**.
  All 13 skips are PDF extractor integration tests blocked by missing
  pdfminer/pdfplumber. PDF support is implemented but its end-to-end acceptance
  remains pending; this is not a fully validated PDF handoff.
- Scoped Ruff check: **passed** using the repository's existing lint rules.
- The PDF fixture itself was read successfully by installed pypdf, with its
  embedded font verified. Shared column/glyph/font checks and DOCX integration
  ran; they do not replace exercising the specified PDF extraction stack.
- Test runner: the primary checkout's `.venv/bin/python` (Python 3.11.18,
  pytest 9.2.0), `PYTHONDONTWRITEBYTECODE=1`, `-p no:cacheprovider`, and
  `PYTHONPATH` including this worktree and the cached PyYAML archive at
  `/Users/sanketmuchhala/.cache/uv/archive-v0/sGur7td6XWU7ohxI`.
  No project-cache files or generated fixtures were committed.

To reproduce after installing runtime dependencies in the integrating environment:

```sh
python -m pytest tests/ats_audit/
ruff check tailor/ats_audit tests/ats_audit
```

Run with all PDF tests enabled before accepting PDF support. The PDF stack is
covered by tests for clean text, header/footer contacts, both column stream
orders, mixed dates, glyph/empty bullets, stranded headings, font embedding,
image-only files, and corrupt files.

## Limits to retain in the UI

- PDF “header/footer” means configurable geometric bands (default 36 pt), not
  semantic PDF tags. A contact line inside those bands is treated as peripheral.
- DOCX cannot establish implicit Word pagination without rendering. Explicit
  page/section breaks are inspected; review the rendered PDF for actual fit.
- Column/gutter, unknown-heading, date-style, and decorative-glyph checks are
  explainable heuristics; they do not predict a vendor parser's exact behavior.
- Word/body tables and textboxes remain visible in raw text but are excluded
  from ordinary-body contact checks and receive a layout-order warning.
- No OCR, universal passing percentage, vendor weights, or score blending.
