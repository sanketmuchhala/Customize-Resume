# Resume Tailor v2: progress

## How to resume

- Work happens on branch `feature/v2`, in the worktree `.worktrees/feature-v2` (created from main `71e8934`).
- If the worktree is gone: `git worktree add .worktrees/feature-v2 feature/v2`, then copy `.env` and `data/` from the main checkout (both are git-ignored).
- Find the first unchecked box below and continue from there. Each phase ends with a commit named "Phase N: ...".
- Before every commit: `uv run pytest` and `uv run ruff check` (once ruff is added).
- Quality bar: never invent anything. Every bullet, number, tool, skill and certification must trace to `master_resume.json` or the Skills database.
- Never commit `data/`, `*.db`, `.env`, the resume or generated outputs. `tests/test_repo_hygiene.py` checks this.

## Agreed decisions (from planning)

- Push target after merge: `origin` (Sanket's repo, a shared project). Merge into main locally with a merge commit, then ask the user before pushing.
- The name and contact block stays centered. Only section headings and their content move left.
- If a bullet can't fit 1 or 2 lines after tightening: keep the closest valid text (or the original), flag it in Review, and still allow export.
- Skills lines: every skill already on the master's lines, plus database skills that match the JD (placed and deduped). Other proven skills are added only to fill page 2.
- Python Developer: 4 bullets (top 4 of 5); never trimmed. Role budgets live in config.
- My years of experience come from role dates; the internship counts at half weight.
- Lint: ruff (pyflakes, pycodestyle errors, import order).
- Database: SQLite at `data/tailor.db` through SQLAlchemy 2.
- Fetching: httpx, then Playwright through the installed Chrome. No login handling; pages behind a login are marked "needs paste".
- Quality-review page images show the real resume, so they stay in `data/quality-review/`. Only the written critique is committed, unless the user says the images are fine to publish.

## Phase 0: Setup
- [x] Worktree and branch `feature/v2`
- [x] PROGRESS.md with every phase as a checklist
- [x] `.gitignore` covers `*.db` and `*.sqlite*`; hygiene test extended
- [x] Default model id in `config/settings.toml` set to the one in use locally

## Phase 1: Page length and bullet budget
- [x] `[budget]` config: max_pages 2, min_pages 1.5, per-role min/max (by role position), fill_relevance
- [x] Page fill measured from the rendered PDF (`tailor/render/measure.py`, pdfium character boxes)
- [x] Selection applies role budgets (Network Analyst 5, Python Developer 4, IT Support 3, or 4 for fill)
- [x] Fit loop trims: project/lab bullets, then whole projects, then IT Support's 4th
- [x] Fit loop fills: keeps the fullest version that fits (all relevant project/lab bullets, IT Support's 4th if relevant). Extra proven skills join this list in Phase 5, once the database exists.
- [x] Audit records page fill (`page_fill`) and bullets per role (`bullet_budget`)
- [x] Tests: over-long trimmed to 2 pages; short filled to at least 1.5; role counts always hold (`tests/test_budget.py`)
- [x] ruff added; `uv run ruff check` is clean

## Phase 2: Line length measured from the docx
- [ ] Measure the bullet paragraph's font, size, indent and usable width from the template
- [ ] Measure text width with fontTools (Pillow as a cross-check) using the real font file
- [ ] Calibrate against line counts in the rendered master PDF; record max characters per line
- [ ] Rules: 1 or 2 lines, never 3; last line at least 40% of the width
- [ ] Rewrite tightens or rephrases rule breakers, then re-checks; flags if still failing
- [ ] Review screen shows measured width per bullet
- [ ] Tests: a 3-line bullet is rejected; a one-word last line is reworked

## Phase 3: Layout
- [ ] Section headings and centered section content left-aligned; name block stays centered
- [ ] Single column kept
- [ ] Golden test passes with only the alignment change; before/after page images

## Phase 4: Skills database and page
- [ ] SQLAlchemy models: Skill (name, canonical, aliases, category, proficiency, used_in, evidence, first/last used, notes), JD demand
- [ ] Seed from the master's skills
- [ ] Skills API: CRUD, search, category filter, evidence lookup
- [ ] Skills page: browse, search, filter, add, edit, delete, where it's proven
- [ ] Discover: AI suggests skills with evidence; one-click approve; never auto-adds
- [ ] Unproven skills (no evidence, no proficiency) shown as unproven and kept off resumes

## Phase 5: Automatic skill placement
- [ ] Remove the "I have this / Undecided / Leave out" UI
- [ ] JD terms in the database (aliases too) placed automatically under the right category and deduped
- [ ] Not in the database: left out and listed in a Gaps panel with "Add to my skills"
- [ ] Frameworks follow the same rule
- [ ] Placement reasons logged in audit_report

## Phase 6: Relevance and match scoring
- [ ] Skill weight: recency decay, proficiency, evidence strength, JD demand over time
- [ ] Extraction: required/preferred, years, education, clearance, citizenship, location/onsite
- [ ] Job match score from weighted parts (weights in config)
- [ ] Hard flags shown separately
- [ ] Output: score, breakdown chart, top 5 strengths, top 5 gaps, verdict with reason
- [ ] Bullet relevance uses the same engine
- [ ] Unit tests for the scoring math

## Phase 7: Job links and batch mode
- [ ] URLs (one per line) or pasted text on the new application screen
- [ ] Fetch and extract: Greenhouse, Lever, Workday, Ashby, iCIMS, career pages; Playwright when JS is needed
- [ ] Blocked or login pages marked "needs paste"
- [ ] Fetched content treated as untrusted (extraction only)
- [ ] Jobs dashboard: company, title, score, flags, status; sort and filter
- [ ] Background queue with progress
- [ ] Export each, or download all as a zip with clear names
- [ ] Each job keeps its own resume, history and versions in the database

## Phase 8: Collaborative export page
- [ ] Live document preview from the real pipeline, refreshed after every change
- [ ] Chat turns requests into structured edit ops, shows a diff, applies on click
- [ ] Every edit runs the full validator; failures explained with the closest valid alternative
- [ ] Inline editing of bullets and skill lines
- [ ] Version history: undo, redo, named snapshots, export from any version

## Phase 9: Content quality
- [ ] Strong specific verbs; no verb repeated within a role; substance first; outcomes only from the source
- [ ] Banned phrases, em dashes and buzzwords enforced; no repeated sentence patterns
- [ ] Bold only database skill terms, at most 2 per bullet
- [ ] Samples: SOC analyst, GRC analyst, IT/systems administration
- [ ] Render, rasterize, critique as a recruiter, fix and repeat
- [ ] `docs/quality-review.md`

## Phase 10: Finish and merge
- [ ] Full test suite, golden test and ruff pass
- [ ] README updated (features, setup, start command, scoring, no-invention guarantee, screenshots)
- [ ] PROGRESS.md fully checked off with a final summary
- [ ] Merge `feature/v2` into main locally with a merge commit
- [ ] Ask before pushing to origin

---

## Log

### Phase 0 (done)
- Done: worktree, PROGRESS.md, ignore rules for database files, hygiene test covers `data/tailor.db`, `*.sqlite` and `data/quality-review/`.
- Decisions: see "Agreed decisions" above.
- Open issues: none.
- Tests: 136 passed (full suite, LibreOffice tests included).

### Phase 1 (done)
- Done:
  - `Budget` in `tailor/config.py`, read from `[budget]` in `config/settings.toml`. The old `render.max_pages` is still read as a fallback.
  - `tailor/render/measure.py` reads pages and last-page fill from the PDF.
  - `select()` takes the budget: role bullets are ranked by relevance plus a small impact tiebreak (`impact()` in `tailor/pipeline/match.py`: stated number or outcome), then cut to the role's max. Bullets between min and max go to `optional_ids`, and only if they mention a JD term and score at least `fill_relevance` x the role's best.
  - Fit loop (`tailor/render/fit.py`): one removal order (projects and labs, then optional role bullets, then education details); it keeps the fullest version that fits.
  - New model fields: `page_fill`, `optional_ids`, `excluded_ids` (for Phase 8 manual removals). `dropped_ids` is recomputed on every export.
- Decisions:
  - Role budgets are keyed by role position (newest first), not by employer name, so no employer names sit in the public config.
  - "Fill" and "trim" use one removal order: projects first, then IT Support's 4th. The 4th is only a candidate when relevant.
  - When even the fullest version is under 1.5 pages, `page_fill` fails with a plain reason ("every relevant item is already on the page"). Nothing is invented to fill it.
- Results on the real resume (SOC sample): 1.94 pages, nothing trimmed; budget 5/4/3; every check passed.
- Open issues: extra proven skills as page filler wait for the Skills database (Phase 4/5).
- Tests: 141 passed; ruff clean.
