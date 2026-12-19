# Phase 1 changes: three-layer scoring foundation

Spec: [`next-phase-blueprint.md`](next-phase-blueprint.md). Checklist and logs: [`PROGRESS.md`](PROGRESS.md).
Range on `main`: `d3817c1..f836843` (14 commits, 40 files, +4,605 / -10).

Phase 1 adds the scoring foundation: a per-run design record, one editable rubric, a resume quality
score that never sees the job description (Layer A), and an ATS parse audit of the exported files
(Layer C). The work came from two parallel branches: `feature/next-phase` (core) and `codex/ats-audit`
(standalone audit). Both were merged into `main` and wired together.

## The three layers

| Layer | Question it answers | Input | Output | Where |
|---|---|---|---|---|
| A: Resume quality | Is this a well-written resume? | What the reader sees (no JD) | 0-100, band, 4 categories, line-level deductions | `tailor/scoring/quality.py` |
| B: Job match | How well does it fit this job? | Resume + JD | Existing match score (unchanged in this phase) | `tailor/pipeline/score.py` |
| C: ATS parse audit | Can a parser read the exported files? | The exported PDF and .docx | Pass/Warn/Fail findings + raw extracted text, **no percentage** | `tailor/ats_audit/` |

Rules the code enforces:
- **Layer A never takes a JD.** It scores a `ResumeView` that has no JD fields. Tests check that changing a
  run's job description leaves the Layer A result identical, both directly and through the API.
- **Layer C has no score.** No ATS vendor publishes a pass mark, so none is invented.
- **Fix hints never propose numbers.** Missing-metric hints ask for a real number only if you know one,
  and say "never estimate".
- **Layer A is fast and local.** No model call, no network; a test blocks both and checks under 1 s.

## What was added

### Design record (`tailor/design.py`)
- A `Design` model: template, Letter/A4, page target (1, 2 or Auto), seniority, locale, fonts, spacing,
  margins, section order, hidden sections and hidden bullets.
- It is stored as `TailoredResume.design`, inside each run's JSON and its version snapshots. There is
  **no database column change**, and old runs load with defaults.
- `recommend_pages()` gives the Auto page-target advice.
- The JSON schema is generated into `tailor/schema/design.schema.json`, and a test keeps it current.

### One rubric for all layers (`config/rubric.yaml`)
- Codex's schema is the source of truth:
  - Layer A: score bands, category weights (35/25/20/20), seniority profiles, word lists and thresholds.
  - Layer B: weight presets, the 79 cap and the divergence threshold. These are configuration only so far.
  - Layer C: file size limit, header/footer bands, column gutter, standard headings and date formats.
- `layer_a.checks` (added during the merge) holds Layer A's per-check point values and caps, so no
  weights are hard-coded.
- Loading and validation: `tailor/ats_audit/rubric.py::load_rubric`. Layer A helpers on top of it:
  `tailor/rubric.py` (points per seniority, bands).

### Layer A: resume quality (`tailor/scoring/quality.py`)
- **Categories:**
  - Impact: lines with a verifiable number, weak or duty openers, repeated verbs, tense, thin lines.
  - Brevity and style: page fill, lines per role, wrapped lines, word count, filler words, clichés,
    passive voice, pronouns, long prose blocks.
  - Growth and competency: leadership, teamwork, communication, analytical and initiative signals,
    plus breadth of roles.
  - ATS hygiene: contact details, standard headings, consistent dates, plain bullets, empty lines, and
    Layer C findings on the exported files.
- **Deductions:** each carries `bullet_id`, `check_id`, `category`, `severity`, `point_delta`, `reason`
  and `fix_hint`, so the UI can jump to the line.
- **Cap:** a critical Layer C failure caps ATS hygiene at 40%. The critical failures are:
  - no selectable text
  - contact details outside the page-one body
  - a file that can't be read or parsed
  - genuinely scrambled reading order

  Right-aligned dates, or a sidebar read column by column, give a warning but no cap.
- Hidden or dropped bullets are not scored.

### Layer C: ATS parse audit (`tailor/ats_audit/`, from `codex/ats-audit`)
- `audit_resume_file(path, rubric_path)` reads PDFs three ways, plus .docx in document order:
  - pdfminer.six in raw stream order
  - pdfplumber in visual order
  - pdfplumber in text-flow order
- **Checks:**
  - file readable, file type, file size
  - selectable text
  - contact details in the page-one body (not a header, footer, table or text box)
  - standard section headings
  - consistent date formats
  - bullet and glyph hygiene
  - headings stranded at the bottom of a page
  - font embedding
  - column/sidebar reading order
- `tailor/scoring/ats_audit.py` is a small adapter: it audits a run's newest exported files, caches the
  result, and decides whether a column finding means the text is actually scrambled. The PDF reader
  records its column evidence as structured metadata for this.

### Where to use it
- **API:** `GET /api/runs/{id}/quality` (Layer A) and `GET /api/runs/{id}/ats-audit` (Layer C; asks
  for an export first).
- **CLI:** `uv run tailor score [--run ID] [--pdf FILE] [--docx FILE] [--top N] [--json]`.
- **Doctor:** `uv run tailor doctor` now checks the PDF readers, the rubric file and Chromium (all
  non-fatal).
- **UI:** the export screen's *Download and audit* tab has two separate cards, *Resume quality*
  (Layer A) and *ATS parse audit* (Layer C), with the raw extracted text side by side: PDF stream order,
  PDF visual order and .docx order.

### Dependencies
`pyyaml`, `pdfminer.six` and `pdfplumber` (in `pyproject.toml` and `uv.lock`).

## Tests

| File | Covers |
|---|---|
| `tests/test_quality_score.py` | Rubric rescaling and bands, strong vs weak resumes, line-level deductions, no-digit metric hints, years not counted as metrics, tense/pronoun/passive, mixed dates, missing contact cap, non-standard headings, page fill, hidden bullets, JD invariance, speed with network and model blocked, old runs, schema file current, Auto pages |
| `tests/ats_audit/` | Codex's unit tests: rubric validation, skill aliases, date styles, phone detection, PDF (clean, header/footer contact, column orders, glyphs, stranded headings, fonts, image-only, corrupt) and .docx (headers, tables, text boxes, breaks) |
| `tests/test_ats_audit.py` | Integration on real Chromium PDFs: one column passes; a sidebar warns without a cap; rows read across columns cap Layer A; image-only PDF and header-trapped .docx contact cap Layer A; run-folder adapter and cache |
| `tests/test_scoring_integration.py` | End to end through the app: exported PDF and .docx have no Layer C failures; a master with contact in the Word header honestly fails the .docx check; changing the JD never changes Layer A; editing `rubric.yaml` changes Layer A; no duplicate rubric or parser |
| `tests/test_api.py` | The two new endpoints, with no model calls |

Test fixtures are fictional (`tests/fixtures/resumes.py`, `tests/fixtures/build_docx.py`). The fixture
builder can now put contact details in the body (`contact_in_header=False`); the default is unchanged.

## Verification at `f836843`
- `uv run pytest`: **358 passed, 11 failed, 12 skipped.**
  - The 11 failures were there before this phase (257 passed, 11 failed at the start). They need the
    Calibri font, which the test resumes use, and LibreOffice refuses to substitute it.
  - With the fixture switched to Carlito (metric-compatible), 9 of them pass. The other 2 assert the
    literal font name or a page-length threshold tuned to Calibri.
- `uv run pytest tests/ats_audit/`: **72 passed, 0 skipped.** This includes the 13 PDF tests that were
  skipped where Codex built them.
- `uv run ruff check`: pass.
- `uv run tailor doctor`: all new checks pass.
- `uv run tailor golden`: passes when `master_docx` points at an existing master file. The tracked
  `config/settings.toml` path is left as it is.
- `python -m tools.browser_review` (with Carlito): passed, 11 screenshots, including the new audit tab.

## Known limits
- **Layer C is heuristic:**
  - PDF header/footer detection uses geometric bands, not tags.
  - .docx pagination is unknown without rendering.
  - There is no OCR.
- **Layer A:**
  - No spelling check.
  - Page fill and line wrapping are measured only after an export with the resume's own fonts.
  - Lines starting with "An …" can be read as weak openers.
- **Layer B:** the presets, 79 cap and divergence guard are in the rubric, but `pipeline/score.py`
  doesn't read them yet (Phase 4).

## Next: Phase 2
- HTML templates `classic_harvard`, `standard_engineering` and `compact_high_density`, rendered to
  PDF with Chromium; `master_fidelity` keeps the existing Word pipeline unchanged.
- Letter/A4, the 1/2/Auto page target, and page-fit stages 0-1 (measure, then spacing steps with a
  10pt font floor), on the new templates only.
- A linear .docx builder with contact details in the body.
- UI: template switcher, page controls and a page-fill meter.
