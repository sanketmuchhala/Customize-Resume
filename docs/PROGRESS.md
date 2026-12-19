# Resume Tailor v2: progress

## How to resume

- Work happens on branch `feature/v2`, in the worktree `.worktrees/feature-v2` (created from main `71e8934`).
- If the worktree is gone: `git worktree add .worktrees/feature-v2 feature/v2`, then copy `.env` and `data/` from the main checkout (both are git-ignored).
- Find the first unchecked box below and continue from there. Each phase ends with a commit named "Phase N: ...".
- Before every commit: `uv run pytest` and `uv run ruff check` (once ruff is added).
- Quality bar: never invent anything. Every bullet, number, tool, skill and certification must trace to `master_resume.json` or the Skills database.
- Never commit `data/`, `*.db`, `.env`, the resume or generated outputs. `tests/test_repo_hygiene.py` checks this.

## Agreed decisions (from planning)

- Push target: `origin` (Sanket's repo, a shared project). Changed 2026-12-17: `feature/v2` goes to main through a pull request that Sanket approves, not a local merge.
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
- [x] Measure the bullet paragraph's font, size, indent and usable width from the template (paragraph indent, else numbering, else style chain)
- [x] Measure text width with fontTools using the real font file (bold runs with the bold face); Pillow as a cross-check
- [x] Calibrate against line counts in the rendered master PDF; record max characters per line (`tailor linefit`)
- [x] Rules: 1 or 2 lines, never 3; last line at least 40% of the width (`[lines]` in settings.toml)
- [x] Rewrite tightens or rephrases rule breakers with a measured target, then re-checks; flags if still failing
- [x] Review screen shows measured lines per bullet
- [x] Tests: a 3-line bullet is rejected; a one-word last line is reworked (`tests/test_linefit.py`)

## Phase 3: Layout
- [x] Section headings and centered section content left-aligned; name block stays centered
- [x] Single column kept
- [x] Golden test passes with only the alignment change; before/after page images (`docs/layout-before-after/`, synthetic resume)

## Phase 4: Skills database and page
- [x] SQLAlchemy models: Skill (name, canonical, aliases, category, proficiency, used_in, evidence, first/last used, notes), JD demand
- [x] Seed from the master's skills
- [x] Skills API: CRUD, search, category filter, evidence lookup
- [x] Skills page: browse, search, filter, add, edit, delete, where it's proven
- [x] Discover: AI suggests skills with evidence; one-click approve; never auto-adds
- [x] Unproven skills (no evidence, no proficiency) shown as unproven and kept off resumes

## Phase 5: Automatic skill placement
- [x] Remove the "I have this / Undecided / Leave out" UI
- [x] JD terms in the database (aliases too) placed automatically under the right category and deduped
- [x] Not in the database: left out and listed in a Gaps panel with "Add to my skills"
- [x] Frameworks follow the same rule
- [x] Placement reasons logged in audit_report

## Phase 6: Relevance and match scoring
- [x] Skill weight: recency decay, proficiency, evidence strength, JD demand over time
- [x] Extraction: required/preferred, years, education, clearance, citizenship, location/onsite
- [x] Job match score from weighted parts (weights in config)
- [x] Hard flags shown separately
- [x] Output: score, breakdown chart, top 5 strengths, top 5 gaps, verdict with reason
- [x] Bullet relevance uses the same engine
- [x] Unit tests for the scoring math

## Phase 7: Job links and batch mode
- [x] URLs (one per line) or pasted text on the new application screen
- [x] Fetch and extract: Greenhouse, Lever, Workday, Ashby, iCIMS, career pages; Playwright when JS is needed
- [x] Blocked or login pages marked "needs paste"
- [x] Fetched content treated as untrusted (extraction only)
- [x] Jobs dashboard: company, title, score, flags, status; sort and filter
- [x] Background queue with progress
- [x] Export each, or download all as a zip with clear names
- [x] Each job keeps its own resume, history and versions in the database

## Phase 8: Collaborative export page
- [x] Live document preview from the real pipeline, refreshed after every change
- [x] Chat turns requests into structured edit ops, shows a diff, applies on click
- [x] Every edit runs the full validator; failures explained with the closest valid alternative
- [x] Inline editing of bullets and skill lines
- [x] Version history: undo, redo, named snapshots, export from any version

## Phase 9: Content quality
- [x] Strong specific verbs; no verb repeated within a role; substance first; outcomes only from the source
- [x] Banned phrases, em dashes and buzzwords enforced; no repeated sentence patterns
- [x] Bold only database skill terms, at most 2 per bullet
- [x] Samples: SOC analyst, GRC analyst, IT/systems administration
- [x] Render, rasterize, critique as a recruiter, fix and repeat
- [x] `docs/quality-review.md`

## Phase 10: Finish and merge
- [x] Full test suite, golden test and ruff pass
- [x] README updated (features, setup, start command, scoring, no-invention guarantee, screenshots)
- [x] PROGRESS.md fully checked off with a final summary
- [x] Open a pull request from `feature/v2` into main for Sanket's review (replaces the local merge)
- [x] Asked before pushing to origin (approved 2026-12-17)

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

### Phase 2 (done)
- Done:
  - `tailor/render/linefit.py`: font file index (fontTools, all font folders), `LineFitter` (word wrap with real advance widths, bold face for bold runs), `issues()` (`too_long`, `widow`, each with a measured target in characters), `badness()`, `calibrate()`.
  - `tailor linefit` prints the calibration.
  - Rewrite (`tailor/pipeline/rewrite.py`, prompt `rewrite-v2`):
    - Master bullets that already break the rule are sent with a `line_target`.
    - Line problems are errors in the check, so they get a retry with the target, plus one extra retry only for bullets whose facts are fine but whose length is not.
    - If none fits, the version closest to the rule (the master text included) is kept, with a warning. It is not marked as a fallback.
  - `TailoredBullet.lines` and `last_line`, a `line_fit` audit check, line warnings on hand edits in the API, and a line meter on each Review card.
- Calibration on the real resume:
  - Usable width 527.4 pt (role bullets) and 527.1 pt (project bullets), Calibri 10.
  - Predicted breaks match LibreOffice for 26 of 26 bullets.
  - Longest full line: 127 characters (roles), 128 (projects).
  - fontTools and Pillow agree within 0.11 pt.
  - 16 of the 26 master bullets break the rule as written (2 at 3 lines, 14 with a last line under 40%). The rewrite step works on these.
- Decisions:
  - Width comes from fontTools advance widths without kerning. This matched LibreOffice exactly on every bullet, so no correction factor is used.
  - A bullet that can't be made to fit stays exportable (agreed in planning), and `line_fit` fails with the list of flagged bullets.
- Open issues: the free model is slow with the extra retries (a full rewrite took over 10 minutes). Real-resume results are added to the Phase 3 notes.
- Tests: 150 passed; ruff clean.

### Phase 3 (done)
- Done:
  - `normalize_docx(..., left_align=True)` in `tailor/template/normalize.py`: section headings, and centered paragraphs inside sections, get a paragraph-level `w:jc="left"`. Styles, runs and spacing are untouched. Lines before the first heading and the page header are left alone.
  - Template `BUILDER_VERSION` is now 6, so cached templates rebuild.
  - `run_before_after()` and `tailor golden --before-after` render the reference with and without the change. They pass only if pages and text match and every differing pixel row lies on a moved line.
- Results on the real resume:
  - before/after: 5 headings moved (Education, Skills, Professional Experience, Certifications, Projects). Pages 2 and 2, text identical, every difference on a moved line. Images are in `data/golden/before-after/` (not committed).
  - golden: PASS (page 1 0.036%, page 2 0.000%).
- Decisions: the committed images come from the synthetic resume only, for privacy.
- Open issues:
  - A Phase 2 real-resume run (`tailor run samples/soc_analyst_jd.txt`) was still waiting on the slow free model at commit time. Check `data/runs/harborline-health/` for its result, or rerun it.
  - Consider lowering the OpenAI client's built-in retries, or `timeout_seconds`. A single call can take about 9 minutes today.
- Tests: 155 passed; ruff clean.

### Follow-up after Phase 3
- Real-resume run of the Phase 2 line rules (SOC sample, run 20261212-233629-163247):
  - 22 of 25 bullets met the 1-or-2-line rule; 18 rewritten, 7 needed a retry, 3 kept their original text.
  - 2.00 pages max, 1.77 pages filled; budget 5/4/3.
  - Flagged: python-developer.b5 and reconpy.b1.
  - The Cyberbit labs line was a false flag: it is an inline project (bold label and text in one paragraph), not a bullet.
- Fixes:
  - Inline project lines and the summary are exempt from bullet line rules (`LineFitter.applies`).
  - OpenRouter: the client's hidden retries are off (`max_retries=0`), so one call can no longer stretch to about 9 minutes.
  - An empty reply gets one more try, and 5xx errors are retried twice in our own loop.
- Tests: 156 passed; ruff clean.

### Phase 4 (done)
- Done:
  - `tailor/db.py`: SQLAlchemy 2 models for skills (name, canonical, aliases, category, proficiency, evidence, first/last used, notes) and JD demand (terms per run). The file is opened on first use, so importing the app never creates `data/tailor.db`.
  - Seeding from the master's skills lines is idempotent and never overwrites your edits. The API re-syncs after every master save.
  - Lookup goes through aliases and `config/tech_lexicon.txt` (for example, "Azure AD" finds Microsoft Entra ID).
  - Skills API: list/search/category filter, create, update, delete (refused for skills still on the master's lines), evidence lookup, evidence picker, Discover.
  - Discover (`tailor/pipeline/discover.py`): the AI suggests skills, and the code keeps only those named in the cited master text. Nothing is saved until you click Approve.
  - Skills page (`#/skills`): browse, search, filter, add, edit, delete, see where each skill is proven, Discover.
  - Each new run records the terms its JD asks for (`record_demand`). Deleting a run removes its counts.
- Decisions:
  - Being on the master's skills lines counts as proof (user's call). Status is `proven` (linked evidence), `skills_line` (only on the skills lines) or `unproven` (no evidence, no proficiency; kept off resumes).
  - The database path defaults to `tailor.db` next to `master/` and `runs/`, so tests that point the master at a temp folder get a temp database too.
- Results on the real resume: 53 skills seeded (21 proven, 32 skills-line only).
- Open issues: none.
- Tests: 166 passed; ruff clean.

### Phase 5 (done)
- Done:
  - `tailor/pipeline/placement.py` replaces `missing.py`. For each JD term and each common framework for the industry, it decides:
    - already on your skills lines (master skill, or a database skill tied to one by alias): nothing to do;
    - proven database skill (evidence or proficiency): placed under its category if that is one of your skills lines, else the closest line (frameworks prefer a compliance line); deduped against master skills and other placements;
    - otherwise: a gap. Gaps note an unproven Skills-page entry (`skill_id`) so the UI offers "Prove it" instead of "Add to my skills".
  - Certifications are never placed on skills lines and never added to the Certifications section (the old approval path did that). A missing certification is a gap; it goes on the resume only via the master.
  - Page filler: up to `budget.fill_skills` (6) proven database skills the JD does not ask for, strongest evidence first. The fit loop treats them as one group, dropped first, and keeps them only when the page is under `min_pages` without them.
  - `TailoredResume.placed_skills` and `gaps` replace `missing_skills_review`; old run files still load (the old field is ignored). `Decision`, `MissingSkill`, `decide()` and `POST /decisions` are gone.
  - `POST /api/runs/{id}/placement` places again from the database as it is now; the Fit screen calls it on every visit, and rewrite places again too.
  - `skill_placement` audit check lists each placement with its reason, the filler and the gaps. `no_orphan_skills` now checks placed skills are proven database skills.
  - Fit screen: "Placed from your Skills page" (with reasons) and "Gaps" with "Add to my skills" / "Prove it". The Skills page takes `?add=`, `?edit=` and `&run=`, and returns to the run after saving.
  - `tailor run` (CLI) uses the database too and records JD demand.
- Decisions:
  - Matching a database skill to a JD term uses exact name, alias or lexicon canonical only (no substring matches), so "Python" never pulls in an unrelated skill whose name contains it.
  - Placed skills are never allowed into bullets; they only go on skills lines.
- Results on the real data: Calder Ridge Financial run: 0 placed (the Skills page holds only the master's 53 skills so far), 25 gaps, 3 of them industry frameworks (SOX, GLBA, FFIEC).
- Open issues: none.
- Tests: 175 passed; ruff clean.

### Phase 6 (done)
- Done:
  - `tailor/pipeline/dates.py`: reads role dates ("April 2024 - January 2025", "June 2023 - Present", "2021 - 2022", "03/2020 - 05/2021", seasons), weighted months of experience (a shared month counts once, at the higher weight), and the recency decay.
  - Extraction prompt `extract-v2`: required vs preferred, minimum years, minimum degree (and "or equivalent"), clearance, US citizenship, work setup and location. Code keeps each only when the JD text states it: years must sit next to "years" in the JD, a degree level needs a degree word, clearance and location must appear verbatim, citizenship needs "citizen", work setup needs its word. Preferred terms must be among the kept terms.
  - `tailor/pipeline/score.py`:
    - strength of a skill = proficiency x evidence kind x recency (+0.05 per extra evidence item, at most +0.10);
    - each JD term takes the best strength of any proof (Skills-page skill, skills-line skill, job bullet with its role's recency, project/lab, certification, education); credit = shown_floor + (1 - shown_floor) x strength, 0 if unproven;
    - parts: required, preferred, experience (years / years asked, capped), education; parts the JD gives no data for are dropped and the rest re-weighted;
    - top 5 strengths and gaps; JD demand reorders them (never changes the score);
    - hard flags (years, degree, clearance, citizenship, work setup, location) with ok / warn / fail / check; a fail makes the verdict "Long shot"; verdict bands from config.
  - All weights in `[scoring]` in settings.toml (`Scoring` in config.py).
  - Bullet relevance uses the same engine: requirement weights include the preferred factor, and the role recency boost uses the same decay by end date (position only when dates can't be read).
  - Your details (clearance, citizenship, work setups, places) in `data/profile.json` (git-ignored; hygiene test covers it), `GET/PUT /api/profile`, edited from the Fit screen. Unset details show as "check", never fail.
  - `TailoredResume.match`, recomputed with placement (analyze, every Fit visit, rewrite). History shows the match score and verdict.
  - Fit screen: match ring, verdict and reason, breakdown bars (one per part: score, weight, points; hover text), hard requirements card, top strengths and gaps. Step 1 is now "Match and skills".
- Decisions:
  - Your years: role dates only, internships at half weight (2.5 years on the real master).
  - Shown floor 0.6: with pure multiplication a strongly proven skill from a role that ended two years ago earned only about 0.8, so every match looked weak. Now being shown matters most and strength refines it.
  - Defaults: proficiency strong 1.0 / working 0.9 / learning 0.65 / not set 0.9; evidence job 1.0, project and lab 0.9, cert 0.85, coursework 0.75, skills line only 0.7; half-life 6 years, floor 0.5; undated 0.85.
  - Verdict bands: Strong 75, Good 60, Stretch 45, else Long shot.
- Results on the real data (old v1-extracted runs, so every term counts as required): Harborline Health SOC Analyst 47.5 Stretch; Calder Ridge GRC Analyst 40.0 Long shot; Amazon SDE 9.0 Long shot.
- Real model check (extract-v2, nvidia/nemotron-3.5-super-vl:free, samples/soc_analyst_jd.txt): every hard field matched the posting: 8 preferred terms (CySA+, GCIH, Defender for Endpoint, CrowdStrike Falcon, AWS, Azure, home lab, CTF), 1 year ("1 to 3 years"), bachelor's or equivalent, hybrid in Reston, VA, no clearance, no citizenship; 36 terms.
- Open issues: generic JD keywords ("logging", "policies") can count as gaps even when related skills exist; better lexicon aliases would help (Phase 9 content work).
- Tests: 214 passed (`tests/test_score.py` covers the scoring math); ruff clean.

### Phase 7 (done)
- Done:
  - `tailor/fetch.py`: job boards through their public JSON APIs (Greenhouse incl. embedded frames, Lever incl. EU, Ashby, Workday CXS, SmartRecruiters); any other page (iCIMS, career sites) through its schema.org JobPosting block, else the main visible text; pages built by JavaScript are rendered in your installed Chrome through Playwright and read again.
  - Needs paste: LinkedIn, Indeed, Glassdoor, ZipRecruiter, Wellfound, Handshake (no request is made), sign-in pages (password field, login redirect, "sign in to view"), 401/403/429/503 and other HTTP errors, pages with no posting. Each with a plain reason.
  - Untrusted page text: hidden elements (display:none, hidden, aria-hidden, scripts, forms, nav, footer) are dropped, and the text then goes through the same extraction-only path as a pasted JD. Title, company and location are single-line labels capped in length.
  - Links to this computer or a private network are refused, and an httpx request hook checks every request (redirects included) before it is sent, so a redirect to 127.0.0.1 is never contacted.
  - Jobs in the database (`jobs` and `versions` tables, same SQLite file): link, source, status, progress text, company, title, location, JD text, run id, score, verdict, flags, error. A version row is saved after each step (Analyzed, Rewritten, Exported, Tailored and exported, Rescored, Imported), holding the TailoredResume JSON and the exported file names.
  - `tailor/jobs.py`: one background worker thread runs steps in order (queued, fetching, analyzing, ready; tailoring, done; needs_paste; error). Jobs left mid-step when the app stopped go back on the queue at startup.
  - API: `POST /api/jobs` (links one per line, or a pasted posting; optional tailor-and-export), `GET /api/jobs`, `POST /api/jobs/{id}/paste`, `/retry`, `POST /api/jobs/tailor`, `GET /api/jobs/{id}/versions`, `DELETE /api/jobs/{id}`, `GET /api/jobs/download.zip?ids=&kind=pdf|docx|both`. Pasted runs from the New screen and runs made before Phase 7 get jobs too.
  - UI: New application has "Paste a posting" and "Job links" modes; Jobs page with search, status filter, sort (newest, best match, company), queue progress, per-job actions (Paste posting, Retry, Tailor, Open, PDF, Delete), bulk Tailor selected and Download selected, Download all PDFs. It refreshes every 2.5 s while jobs are working.
- Decisions:
  - One worker, one job at a time: the free model is slow and LibreOffice should not run twice at once.
  - Batch default is score only; tailoring (rewrite and export, minutes per job) is opt-in per batch or per job.
  - Zip names: Company_Title_Name_Resume.pdf, duplicates numbered.
- Live checks (public postings, fake model): Greenhouse (GitLab), Lever (Palantir), Ashby, Workday (NVIDIA) all read with title, company and full text; the NVIDIA page also read through JSON-LD and through Chrome; LinkedIn marked needs paste. A 5-link batch ran through the real worker; two jobs tailored and exported; the zip held 4 clearly named files.
- Open issues: none.
- Tests: 247 passed (`tests/test_fetch.py`, `tests/test_jobs.py`); ruff clean.

### Phase 8 (done)
- Done:
  - `tailor/edits.py`: every change is an EditOp (set_bullet, revert_bullet, remove, restore, move, add_skill), checked in order on a working copy and applied all or nothing. Rewording runs the full validator against the line's master text (no new numbers, dates, tools or names; no banned phrases or characters); line fit and verb variety come back as warnings. Remove and restore cover lines, whole roles and projects, master skills and placed skills; restore can also add back master lines that were not selected. Skills can only come from the master skills lines or proven Skills-page skills ("you" placements survive placing again).
  - Refusals come with the closest version that passes: dashes fixed, or the clause that adds the new fact dropped, ranked by similarity to what was asked; otherwise it says your current wording is the closest.
  - `tailor/pipeline/chat.py` (prompt chat-v1): the model gets the resume lines and ids, the master lines not shown and the skills you can add, never the JD. It returns ops only; failed rewordings get one retry with the reasons; nothing is applied until you click Apply.
  - `tailor/history.py`: undo, redo and "go to step" in the database (`run_history`, `run_heads`); a new edit after undo drops the redo steps. Rewrites and re-placement are recorded once editing has started.
  - Versions: named snapshots join the job's saved versions (Analyzed, Rewritten, Exported, ...); any version can be restored (as an undoable step) or exported on its own into `versions/<id>/` without touching the current resume.
  - Live preview: `POST /api/runs/{id}/draft` runs the real export (fit loop included) into a draft folder and serves page images; skipped when nothing changed.
  - API: `/edits` (with check_only), `/chat`, `/undo`, `/redo`, `/history/{seq}`, `/history`, `/snapshots`, `/versions/{vid}/restore|export|files/{kind}`, `/draft`, `/draft/{page}.png`; `GET /api/runs/{id}?editor=true` adds lines and skills that can be added back.
  - UI: Export is now a two-column page: live preview on the left; Edit (inline lines, move, remove, master wording, add back, skill chips), Chat (proposals as diffs with checkboxes; refused ones show the alternative), History (edit steps, snapshots, restore and export any version) and Download and audit tabs on the right. Undo and Redo in the header and with Ctrl+Z / Ctrl+Shift+Z.
- Checks: driven in Chrome (Playwright) with the synthetic resume: a refused inline edit and its alternative, a chat proposal applied, a snapshot, Ctrl+Z, a version export, a refused skill; light and dark. Real free model (synthetic resume): moved and shortened lines as asked and declined to add an invented "30%".
- Open issues: none.
- Tests: 265 passed (`tests/test_edits.py`); ruff clean.

### Phase 9 (done)
- Done:
  - New writing checks in `validate/lint.py` and `config/lint.toml`: `weak_verb` (Used, Worked, Helped, Responsible ...), `new_outcome` (a result word such as "ensuring" or "reducing" that the master line does not state; word forms matched by stem), `repeated_phrase` (a line that says the same 2 to 6 words more often than its master), `mixed_tense` ("Configured X, and validating Y"). On the Export page weak verbs and mixed tense are warnings; the rest refuse the edit with the closest valid line.
  - Rewrite prompt rewrite-v5: substance first, specific verbs (weak list named), results only from the source, never repeat to lengthen, cut filler not meaning when shortening, verb fits its object, parallel grammar.
  - Bold only on skill terms: master skills lines, proven or on-master Skills-page skills, and lexicon names (`bold_candidates` in `pipeline/run.py`), used by rewrite, hand edits and the bullet PATCH.
  - Bug fix: in the line-fit tiebreak the master text competes only if it passes the writing checks itself (it had let a buzzword line win and caused a third "Built").
  - `tailor quality`: runs sample postings through the whole pipeline into `data/quality/<out>/` (page PNGs, per-sample report, summary); nothing goes into `data/runs`. New sample `samples/it_sysadmin_jd.txt` (fictional).
  - `docs/quality-review.md`: rules, four review rounds and their fixes (made-up examples only).
- Checks: four rounds on the real resume with the free model (pages read each round; reviews kept in `data/quality/`, not committed). Final round: 0 weak openings, 0 invented results, 0 bold problems on all three samples; 1 to 4 lines per resume flagged for line fit.
- Open issues: "keep articles" occasionally adds an odd one; a shortened list can lose its last "and"; a line-fit fallback to master text can bring back a third use of a verb. All minor and fixable on the Export page.
- Tests: 275 passed (`tests/test_quality.py`, new cases in `tests/test_edits.py` and `tests/test_linefit.py`); ruff clean.

### Phase 10 (done)
- Done:
  - Fix: the job queue skips a step that is already waiting for the same job (a job requeued at startup was analyzed twice).
  - Fix: importing old runs onto the dashboard waits while a job is still being worked on and not yet linked to its run (a refresh at that moment listed the job twice).
  - README: features, setup, start command, every screen with new screenshots (Jobs and Skills added), how the match score works, why it never invents anything.
- Checks: 277 tests passed (golden test included); ruff clean. Screenshots use the fictional demo resume only.
- Open issues: the minor Phase 9 wording issues (odd added article, a lost "and" in a shortened list, a third use of a verb after a line-fit fallback).

## Final summary
v2 turns the single-run tailor into an application tracker: a Skills database with proven skills and automatic placement, relevance and match scoring with hard requirements, a Jobs dashboard with job links and batch mode, a collaborative Export page (inline edits, chat, undo and redo, versions, live PDF preview) and content-quality checks with rewrite prompt v5. The rule that nothing is invented holds throughout: every line, number, tool, skill and certification traces to the master resume or a proven skill.

## Next step
None: waiting for review of the pull request into main.

# Next phase: page length, templates, three-layer scoring

Spec: `docs/next-phase-blueprint.md`. Branch `feature/next-phase`, worktree `.worktrees/next-phase`.
Each phase stops for review before the next.

## Step 0: Setup
- [x] Worktree and branch, `.worktrees/` excluded locally
- [x] `CLAUDE.md` with invariants, commands and architecture
- [x] Baseline: pytest and ruff

## Phase 1: Schema, rubric, Layer A, Layer C
- [x] `tailor/design.py` (Design tokens, page target, Auto recommendation) and `tailor/schema/design.schema.json`
- [x] `TailoredResume.design` (stored in snapshots, no DB column change; old runs load with defaults)
- [x] `config/rubric.yaml` and `tailor/rubric.py`
- [x] Layer A: `tailor/scoring/quality.py`, JD-agnostic (`ResumeView` has no JD fields), no LLM, structured deductions
- [x] Layer C: `tailor/scoring/ats_audit.py`, pdfminer.six stream order + pdfplumber visual/flow + docx order, Pass/Warn/Fail
- [x] API `GET /api/runs/{id}/quality`, `GET /api/runs/{id}/ats-audit`; CLI `tailor score`; doctor checks PDF readers and Chromium
- [x] Tests: `tests/test_quality_score.py`, `tests/test_ats_audit.py`, API test; <1s re-score, no LLM or network, JD invariance

### Phase 1 log
- Full summary of every change: [`phase-1-changes.md`](phase-1-changes.md).
- Baseline before any change: 257 passed, 11 failed, 12 skipped. All 11 failures are environmental: the synthetic
  test resumes use Calibri, and this machine has only Carlito, so the font check refuses to render.
- After Phase 1: 283 passed, the same 11 failed, 12 skipped; ruff clean. Layer A on the real master: 9 ms.
- `tailor golden` not run: `config/settings.toml` names `data/master/Resume_Modi.docx`, which is not on this machine.
- Not done (by design): spelling check (needs a dictionary dependency); Layer A's ATS category uses the latest
  Layer C audit only after an export.

## Integration on main: codex/ats-audit + feature/next-phase
- [x] Merged `codex/ats-audit` (standalone Layer C `tailor/ats_audit/`, `config/rubric.yaml`), then `feature/next-phase`
- [x] Codex's `config/rubric.yaml` kept as the source of truth; Layer A's per-check points added as `layer_a.checks`
- [x] Layer A reads category weights, seniority profiles, word lists, thresholds, heading names and date formats
      from the rubric; my own Layer C parser replaced by an adapter over `audit_resume_file`
- [x] Layer C critical fails (and genuinely scrambled reading order) cap ATS hygiene at 40%
- [x] UI: separate Layer A and Layer C cards on Download and audit, with raw extracted text side by side
- [x] Tests: `tests/test_ats_audit.py` (integration), `tests/test_scoring_integration.py` (export end to end,
      JD invariance through the API, rubric.yaml drives Layer A); `CODEX_INTEGRATION_NOTES.md` handled and removed

### Integration log
- Codex's 13 PDF tests that were skipped (no pdfminer/pdfplumber in its sandbox) now run and pass.
- Column checks: right-aligned dates on one-column rows trip the gutter heuristic, so Layer A caps only when text is
  lost or rows are read across columns (`RunAudit.scrambled`, from structured `metadata["column_order"]`).
- Layer A on the real master moved from 86 to 83 with Codex's weights and lists (entry profile weights impact 0.9).
- The synthetic fixture keeps contact in the Word header, so its exported .docx fails `contact_in_body`; a body-contact
  variant (`build(..., contact_in_header=False)`) exports with no Layer C fails.

## Phase 2: Templates 1-4, Letter/A4, Stages 0-1, DOCX builder
- [ ] Not started

## Phase 3: Diagnostics drawer, Content Lock, tick-box pruning
- [ ] Not started

## Phase 4: Templates 5-6, Mirror, embeddings, embedded JSON, locales
- [ ] Not started
