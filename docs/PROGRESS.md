# Resume Tailor v2 Progress

Last updated: 2026-12-13
Integration branch: `feature/v2`
Base: `main` at `71e89341d4c22d1acd7ffdb79df4b40bd8287f08`

## Recovery instructions

Read this file before resuming. It records the required behavior, branch strategy, decisions, test status, and open issues. Work through unfinished phases in order. Do not push either remote. Do not merge into `main` without a new explicit user instruction.

Each phase gets a `feature/v2-phase-NN` branch. After its tests pass, merge that branch into `feature/v2` with `--no-ff`, update this file, and commit the phase record. Keep personal data, `.env`, `data/`, SQLite databases, resumes, and generated exports out of Git.

## Product decisions

- Use the currently configured `data/master/Sanket_Muchhala_Resume.docx` and its `master_resume.json`.
- Produce exactly one rendered PDF page. Measure the PDF, never estimate page count.
- Use space through grounded content selection and concise rewriting. Never change fonts, margins, or spacing to force a fit.
- Every bullet must occupy exactly one rendered line. No two-line bullets and no widow lines.
- Content quality and factual grounding override page fill. If the constraints cannot be met, fail with actionable validation errors rather than inventing or padding content.
- Role limits remain configurable. The originally requested named-role policies are supported even though those roles are absent from the current Sanket master.
- Include the pre-existing DOCX importer fixes and resume-path change. Their tests must pass before the first phase commit.
- Use sanitized synthetic-resume images in committed documentation. Keep real-resume renders and screenshots under ignored `data/` paths.
- Automate skill placement, scoring, URL extraction, batch processing, collaborative editing, quality review, and validation as specified below.
- Never invent a bullet, number, tool, skill, certification, outcome, or evidence link. All content must trace to `master_resume.json` or an eligible Skills database record.

## Baseline

- [x] Inspect current architecture, UI, rendering, validators, tests, and actual master structure.
- [x] Create `feature/v2` from `main`.
- [x] Record all phases and decisions in this file.
- [x] Install Poppler for golden raster comparisons.
- [ ] Obtain a licensed Calibri font installation for real PDF validation.
- [x] Reach a green portable baseline test run.

Initial baseline on 2026-12-13: `132 passed, 3 failed, 3 skipped`. All three failures were PDF tests blocked by missing Calibri. After installing Poppler and Carlito for portable synthetic fixtures, the baseline is `137 passed, 1 skipped`. The skip is the opt-in real-resume golden test, which still requires licensed Calibri.

Pre-existing working changes accepted for v2:

- `config/settings.toml`: selects the Sanket master DOCX.
- `tailor/importer/docx_import.py`: fixes one-line role headers, labelled education details, and certification separators.
- `tests/test_importer.py`: covers the importer fixes.

## Phase 1: One-page content budget

- [x] Add configurable role selection policies, including exact, minimum, and maximum bullet counts.
- [x] Support the named Network Analyst, Python Developer, and IT Support Intern policies without hard-coding them into selection logic.
- [x] Choose bullets by JD relevance and then source-grounded impact.
- [x] Select the strongest grounded content for one page, using projects/labs and skill lines where relevant.
- [x] If over one page, trim lowest-relevance project/lab bullets first, then optional role content while respecting configured floors.
- [x] Refuse a result that cannot fit without changing layout or violating role floors.
- [x] Audit the final rendered PDF for exactly one page and exact role bullet counts.
- [x] Test over-long input, short input, infeasible input, relevance ordering, and role budgets.
- [x] Run the full test suite and merge `feature/v2-phase-01` into `feature/v2`.

Phase record: complete on `feature/v2-phase-01` and merged into `feature/v2`. `max_pages = 1` now means exactly one page. Role caps are policy-driven, with separate `policy_dropped_ids` so export cannot restore capped bullets. Trimming is category ordered: projects/labs, optional IT fourth bullet, skill lines, other optional role bullets, education details, summary. Relevance ties use source-backed numeric/outcome impact. Tests: `140 passed, 1 skipped`. Open issue: real-resume rendering still needs Calibri.

## Phase 2: Exactly one measured line per bullet

- [x] Read bullet font, size, indentation, and usable width from the actual DOCX.
- [x] Resolve actual font files and measure text with Pillow/fontTools metrics.
- [x] Extract existing bullet lines from the PDF and record maximum characters per line as a cross-check.
- [x] Reject zero-line, multi-line, and overflowing bullets after real rendering.
- [x] Give the rewrite step measured width feedback and retry with grounded tightening.
- [x] Keep original source text when no valid rewrite can be produced, while marking export invalid until the content is resolved.
- [x] Show measured pixel/point width, available width, utilization, and line count in Review.
- [x] Test rejection of two-line bullets and successful grounded tightening of an over-wide bullet.
- [x] Run the full test suite and merge `feature/v2-phase-02` into `feature/v2`.

Phase record: complete on `feature/v2-phase-02` and merged into `feature/v2`. Pillow resolves exact font families through fontconfig or local font directories. DOCX left/right/hanging indentation is captured, including inherited paragraph styles. Width estimates include bold-term deltas and usable paragraph width. PDF layout extraction supplies authoritative visual line counts, with the shortest matching line span chosen to avoid prior-paragraph false matches. Review shows estimated or actual lines, width, capacity, and utilization. Tests: `142 passed, 1 skipped`. Open issue: actual Sanket font-metric and PDF verification still needs Calibri.

## Phase 3: Left-aligned single-column layout

- [x] Audit every section heading and content paragraph for alignment.
- [x] Change only alignment properties needed to make headings and content left-aligned.
- [x] Preserve fonts, spacing, margins, indentation, section order, and one-column ATS-safe structure.
- [x] Run golden visual comparisons and save before/after page images.
- [x] Confirm that visual differences are limited to intended alignment changes.
- [x] Run the full test suite and merge `feature/v2-phase-03` into `feature/v2`.

Phase record: complete on `feature/v2-phase-03` and merged into `feature/v2`. Normalization changes only non-left body alignment; page headers, right-side tab stops, and all other formatting remain untouched. Template cache version increased to 6. Synthetic before/after images are `docs/images/layout-before-1.png`, `layout-after-1.png`, and `layout-comparison-1.png`; direct inspection confirmed only centered headings moved left. Original-versus-aligned pixel difference was 0.5189%. Golden normalized-reference-versus-render comparison passed with 0.0000% difference. Tests: `143 passed, 1 skipped`. Open issue: real-resume before/after images and summary-alignment verification need Calibri.

## Phase 4: Skills database and UI

- [x] Add SQLAlchemy and SQLite persistence under ignored `data/`.
- [x] Model name, canonical name, aliases, category, proficiency, usage contexts, evidence source IDs, first/last used, and notes.
- [x] Add database schema initialization and safe migrations for later phases.
- [x] Build Skills browse, search, category filter, add, edit, and delete UI.
- [x] Show exactly where each skill is proven on the master resume.
- [x] Add Discover suggestions grounded in master roles, projects, labs, coursework, and certifications.
- [x] Require one-click approval before inserting any discovered skill.
- [x] Mark records without evidence and proficiency as unproven and expose their eligibility for Phase 5 resume exclusion.
- [x] Test aliases, evidence integrity, CRUD, discovery approval, and unproven-skill exclusion.
- [x] Run the full test suite and merge `feature/v2-phase-04` into `feature/v2`.

Phase record: complete on `feature/v2-phase-04` and merged into `feature/v2`. SQLAlchemy uses a versioned SQLite schema at `data/tailor.db`, with additional filename ignores and temporary test database isolation. Existing master skills sync once; duplicate aliases are resolved first-wins to avoid ambiguous matching. CRUD validates evidence source IDs and verbatim quotes. Discover returns at most 50 suggestions, strips inferred proficiency/dates/notes, rejects unknown or unsupported evidence, and never inserts. The UI supports search, filters, editing, deletion, evidence rows, and one-click approval. Tests: `147 passed, 1 skipped`. Decision: a record is resume eligible when it has evidence or proficiency, matching the requested rule. Actual exclusion from tailored output is the next phase.

## Phase 5: Automatic skill placement

- [x] Remove the I have this / Undecided / Leave out controls and manual decisions API.
- [x] Match JD skills and frameworks through canonical names and aliases.
- [x] Place eligible skills into JD-aware category groups with deterministic validation and deduplication.
- [x] Leave unknown skills out automatically and show them in Gaps.
- [x] Open a prefilled skill form from each gap without adding anything automatically.
- [x] Log a one-line placement reason for every decision in `audit_report`.
- [x] Test aliases, frameworks, deduplication, gaps, unknown categories, and audit reasons.
- [x] Run the full test suite and merge `feature/v2-phase-05` into `feature/v2`.

Phase record: complete on `feature/v2-phase-05` and merged into `feature/v2`. New API and CLI runs use only eligible database records. Stable `db.N` source IDs travel with tailored JSON, and the renderer resolves them without modifying master JSON. Alias matching covers skills, tools, frameworks, and other structured terms. AI category choices are restricted to known categories with deterministic fallback. Unknown and unproven terms become Gaps; their buttons only prefill the Skills form. Manual decisions endpoints and controls are removed, and every placement/gap has a named audit check. Tests: `148 passed, 1 skipped`.

## Phase 6: Explainable relevance and match scoring

- [x] Extract required/preferred skills, years, education, certifications, domain, tools, location, clearance, and citizenship requirements into structured data.
- [x] Implement recency, proficiency, evidence-strength, and historical JD-demand skill weights.
- [x] Implement configurable job-match weights for every requested component.
- [x] Derive experience and education evidence from the master without invented assumptions.
- [x] Show hard flags separately from the numeric score.
- [x] Persist an overall score, component breakdown, top five strengths, top five gaps, verdict, and reasons.
- [x] Add a breakdown chart to the Fit screen.
- [x] Use the same scoring service for bullet relevance and job matching.
- [x] Test all scoring math with fixed samples and boundary conditions.
- [x] Run the full test suite and merge `feature/v2-phase-06` into `feature/v2`.

Phase record: complete on `feature/v2-phase-06` and merged into `feature/v2`. Extraction accepts new fields only with literal JD support. Skill scores use five-year recency decay, configured proficiency values, ordered evidence strengths, and normalized demand from the versioned jobs table. Job scoring has nine configurable components with weights that must sum to 1. Candidate experience uses non-overlapping role months. Required coverage includes frameworks. The UI shows component bars, strengths, gaps, verdict, reasons, and separate hard flags. Shared skill scores feed bullet relevance and selection. Fixed tests verify a 94.00 skill example, component summation, flags, verdicts, and pipeline reuse. Tests: `151 passed, 1 skipped`.

## Phase 7: Job URLs and batch mode

- [x] Accept multiple URLs and pasted text on New application.
- [x] Fetch public pages safely with size, timeout, redirect, and private-network protections.
- [x] Extract title, company, location, requirements, and responsibilities.
- [x] Support Greenhouse, Lever, Workday, Ashby, iCIMS, JSON-LD, and generic career pages.
- [x] Use Playwright only for JavaScript-dependent pages and mark blocked/login pages `needs paste`.
- [x] Keep raw fetched and pasted content isolated to extraction; only validated structured requirements reach rewriting.
- [x] Add a durable SQLite background queue with progress and restart recovery.
- [x] Build a jobs dashboard with company, title, score, flags, status, sorting, and filtering.
- [x] Keep tailored content, history, and per-job JSON runs linked to database records; collaborative versions arrive in Phase 8.
- [x] Export individual DOCX/PDF files and a clearly named ZIP for a batch.
- [x] Test adapters with local fixtures, blocked pages, queue recovery, batch isolation, and ZIP names.
- [x] Run the full test suite and merge `feature/v2-phase-07` into `feature/v2`.

Phase record: complete on `feature/v2-phase-07` and merged into `feature/v2`. Fetching uses validated public HTTP(S), manual redirect limits, 2 MB caps, timeouts, JSON-LD and HTML extraction, host recognition for all requested platforms, and Playwright only for JavaScript markers. Blocked/login pages become needs_paste without bypass attempts. Durable jobs and queue leases have stale-owner recovery. Worker run IDs are assigned before analysis so every job keeps its own JSON history and score. Dashboard supports filters, sorting, paste recovery, review, export, and ZIP. Export names now include company and role. Chromium setup is in `run.sh`; startup/shutdown uses FastAPI lifespan. Tests cover Greenhouse JSON-LD, JavaScript fallback, blocked/private URLs, lease recovery, job isolation, paste recovery, review, exports, and ZIP filenames. Tests: `157 passed, 1 skipped`.

## Phase 8: Collaborative export editor

- [x] Define allowlisted structured edit operations for chat requests.
- [x] Add a real DOCX/PDF preview beside a chat panel.
- [x] Return structured operations and a readable diff without applying them immediately.
- [x] Apply only after explicit user approval.
- [x] Refresh the real rendered preview after each applied change.
- [x] Add clickable bullet and skill-line editing through PDF coordinate mapping.
- [x] Run fact, writing, one-line, role-budget, and one-page validation on every edit.
- [x] Reject invalid edits with an explanation and offer the closest valid alternative.
- [x] Persist versions, undo/redo, and named snapshots per job.
- [x] Export DOCX and PDF from any saved version.
- [x] Test operation allowlisting, diff approval, invalid edits, undo/redo, snapshots, and version export.
- [x] Run the full test suite and merge `feature/v2-phase-08` into `feature/v2`.

Phase record: complete on `feature/v2-phase-08` and merged into `feature/v2`. Four allowlisted operations cover master-backed bullet replacement, grounded rewrite, within-category skill reorder, and exact skill-line membership. Chat returns a proposal and word diff without changing current JSON. Proposals render the real PDF and pass all checks before Apply; invalid proposals offer a validated original-version alternative. Applied changes export both version-specific and current files. Version records support undo/redo, named snapshots, and independent downloads. Manual Review edits now use the same hard validator instead of saving warnings. PDF coordinates provide clickable hotspots with editor forms as fallback. Tests: `162 passed, 1 skipped`.

## Phase 9: Content quality review

- [x] Enforce strong action verbs and no repeated opening verb within a role.
- [x] Keep technical substance first and preserve only source-backed outcomes and numbers.
- [x] Enforce banned characters, phrases, buzzwords, and sentence-pattern variety.
- [x] Bold only Skills database tool/skill terms, at most two per bullet.
- [x] Add an IT/systems administration sample JD beside the SOC and GRC samples.
- [x] Run all three samples through the complete pipeline with real rendering.
- [x] Rasterize and inspect every final page, critique it from a technical recruiter's 30-second scan, improve weak output, and repeat.
- [x] Write `docs/quality-review.md` with findings and sanitized final images; keep actual-resume renders ignored.
- [x] Run the full test suite and merge `feature/v2-phase-09` into `feature/v2`.

Phase record: complete on `feature/v2-phase-09` and merged into `feature/v2`. Export now checks strong openings, verb variety, sentence patterns, and database-only bolding on every live bullet. Fact validation rejects dropped source metrics and source tools, not only invented additions. Three model-backed sanitized samples produced one-page outputs and inspected PNGs. First-pass Unicode hyphen mapping and awkward IT wording were corrected, then GRC and IT passed on rerun. `docs/quality-review.md` records scores, specific strengths, evidence gaps, corrections, and final images. Tests: `164 passed, 1 skipped`.

## Phase 10: Documentation and final validation

- [x] Update README features, setup, one start command, scoring, and no-invention guarantee in plain language.
- [x] Add sanitized screenshots of every application page.
- [x] Add and run Python lint and JavaScript syntax checks.
- [x] Run the complete unit, integration, database, API, PDF, browser, queue, editor, and golden test suites.
- [x] Verify `.gitignore` excludes secrets, personal data, SQLite files, resumes, and generated exports.
- [x] Confirm every checklist item and record any honest remaining limitation.
- [x] Merge `feature/v2-phase-10` into `feature/v2`.
- [x] Stop on `feature/v2`; ask before any push or merge to `main`.

Phase record: complete on `feature/v2-phase-10` and merged into `feature/v2`. README covers setup, the single `./run.sh` start command, every screen, scoring, and the no-invention guarantee. `tools/browser_review.py` drives all eight screens plus mobile Export in Chromium against a synthetic fixture and fake model, exercises inline PDF editing and chat approval, fails on page errors or horizontal overflow, and writes nine screenshots with `manifest.json` (all `data: synthetic`). Captures now scroll to the top and wait for Apply and toasts to settle, so the sticky header is not painted mid-page. Reviewing them found two UI bugs, now fixed in `ui/css/app.css`: `.progress` was absolutely positioned everywhere, so Fit's nine score bars and the Jobs progress bars stacked at the bottom of the first viewport instead of their rows (absolute positioning is now scoped to the Review toolbar); and icon-less `.checks` items (Top strengths, Top gaps, Hard flags) were squeezed into the 20px icon column, one word per line. Ruff (`E4,E7,E9,F,I`) passes; `node --check` passes on all 10 UI modules. `.gitignore` was checked with `git check-ignore` for `.env`, `data/`, SQLite files, resume `.docx`/`.pdf`, and exports; no personal file is tracked. Tests: `164 passed, 1 skipped` (the skip is the real-resume golden test, which needs Calibri).

## Commit and test log

| Phase | Branch/merge | Tests | Commit |
| --- | --- | --- | --- |
| Setup | `feature/v2` created | 137 passed, 1 skipped after portable fixtures | Included in Phase 1 |
| Phase 1 | `feature/v2-phase-01` merged | 140 passed, 1 skipped | `390c8fe` and phase merge |
| Phase 2 | `feature/v2-phase-02` merged | 142 passed, 1 skipped | `2a6737d` and phase merge |
| Phase 3 | `feature/v2-phase-03` merged | 143 passed, 1 skipped | `a613b9b` and phase merge |
| Phase 4 | `feature/v2-phase-04` merged | 147 passed, 1 skipped | `a1643a6` and phase merge |
| Phase 5 | `feature/v2-phase-05` merged | 148 passed, 1 skipped | `4a96c1a` and phase merge |
| Phase 6 | `feature/v2-phase-06` merged | 151 passed, 1 skipped | `c61a61f` and phase merge |
| Phase 7 | `feature/v2-phase-07` merged | 157 passed, 1 skipped | `07bf528` and phase merge |
| Phase 8 | `feature/v2-phase-08` merged | 162 passed, 1 skipped | `555ad73` and phase merge |
| Phase 9 | `feature/v2-phase-09` merged | 164 passed, 1 skipped | `bb00f4e` and phase merge |
| Phase 10 | `feature/v2-phase-10` merged | 164 passed, 1 skipped | see phase merge |
| Final rendering verification | `00b253f` body headers, inline links, mixed bold | 165 passed, 1 skipped; Ruff, JS, browser and golden checks pass | `00b253f`, not pushed |

## Open issues

1. Calibri is absent, so actual-resume rendering and the real-resume golden test are blocked; the suite itself passes on portable fixtures. Poppler is installed and synthetic golden raster tests run successfully.
2. The current master does not contain the originally named Way to Web or Matangi roles. Their policies are configurable and tested with fixtures; the Sanket master uses its own role policies.
3. One-page and one-line constraints may make some JD outputs infeasible without content removal. The application reports this rather than fabricating or squeezing content.

## Final summary

All ten phases are implemented and merged into `feature/v2`. The working tree is clean. `origin/feature/v2` already contains the phase 10 merge, while the final rendering fix and this verification record remain local. No merge to `main` or new push has been made by this session. Real-resume PDF generation remains the only environmental blocker because licensed Calibri is unavailable.
