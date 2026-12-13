# Resume Tailor

Resume Tailor is a local web app that adapts a master resume to a job description and exports a matching DOCX and PDF.

The central rule is simple: it never invents anything. Every bullet, number, tool, skill, and certification must trace to `master_resume.json` or an eligible record in your Skills database.

## What it does

- Produces exactly one rendered PDF page without changing fonts, margins, or spacing to force a fit.
- Keeps every bullet to one measured rendered line.
- Selects content by job relevance and source-backed impact, with configurable role bullet limits.
- Stores skills, aliases, proficiency, usage dates, and evidence in a local SQLite database.
- Places proven skills automatically and leaves unknown or unproven requirements in Gaps.
- Scores job fit with visible component breakdowns and separate hard flags.
- Accepts pasted job descriptions and batches of public job URLs.
- Processes jobs through a durable local queue with paste recovery and individual or ZIP exports.
- Provides a real PDF editor with chat proposals, inline edits, diffs, versions, undo, redo, and named snapshots.
- Checks source facts, writing quality, line width, bullet budgets, and page count on every edit and export.

## Requirements

- Windows, macOS, or Linux with Python 3.11 or later
- [uv](https://docs.astral.sh/uv/) for Python and dependencies
- LibreOffice for PDF rendering
- The exact fonts used by your resume. Missing fonts stop export rather than causing a silent substitution.
- An [OpenRouter API key](https://openrouter.ai/keys) in `.env`
- Poppler, only for golden image comparisons

## Setup and start

1. Clone the repository and open a terminal in it.
2. Put your resume in `data/master/` and set `paths.master_docx` in `config/settings.toml`.
3. Put `OPENROUTER_API_KEY=your_key` in `.env`.
4. Run:

   ```sh
   ./run.sh
   ```

The script installs dependencies and Chromium, checks the API key, LibreOffice, fonts, and master resume, then opens <http://127.0.0.1:8765/>.

On Windows PowerShell:

```powershell
.\run.ps1
```

To check setup without starting the app:

```sh
uv run tailor doctor
```

`data/` and `.env` are ignored. Your resume, database, runs, and API key stay on your computer. Text needed for extraction, rewriting, skill discovery, and chat is sent to your configured OpenRouter model. Raw job pages go only through requirement extraction and never into the rewrite prompt.

## Workflow

### 1. Master resume

Import your DOCX and check the parsed sections, bullets, skills, and source IDs. This is the factual source for all later versions.

### 2. Skills

Browse, search, add, edit, or delete skills. A record can contain:

- Display and canonical names
- Aliases such as Entra ID and Azure AD
- Category and proficiency: learning, working, or strong
- First and last used dates
- Job, project, lab, coursework, or certification evidence
- Evidence source IDs and an optional exact quote
- Notes

Discover suggests skills found in master evidence. It never inserts a suggestion by itself. Review the evidence and approve each addition explicitly. A skill with no evidence and no proficiency is unproven and cannot appear on a tailored resume.

### 3. New application and Jobs

Paste one full job description or enter public posting URLs one per line. Greenhouse, Lever, Workday, Ashby, iCIMS, JSON-LD, and general career pages are supported. JavaScript-dependent pages can use Playwright. Login pages and blocked sites become `needs_paste`; the app does not bypass them.

The Jobs dashboard shows status, match score, flags, progress, and exports. Jobs can be filtered and sorted. Each keeps its own tailored JSON and version history. Download individual DOCX or PDF files, or all exported jobs as a ZIP named with candidate, company, and role.

### 4. Fit and Gaps

Review the match score, component bars, top strengths, top gaps, verdict, and hard flags. Proven skills are placed automatically with an audit reason. Unknown or unproven terms stay off the resume. Add to my skills opens a prefilled form and never saves until you confirm.

### 5. Review bullets

Compare master and tailored text, accept, edit, or revert. The display includes measured width, available width, utilization, and rendered line count. Invalid edits are rejected instead of being saved with warnings.

### 6. Export and edit

The left side shows the real rendered PDF. The right side contains chat and version controls.

- Ask for a change in plain English and review the structured operations and diff.
- Apply only after the complete validator passes.
- Click a bullet or skill line in the PDF for direct editing.
- Use undo, redo, and named snapshots.
- Export DOCX and PDF from any saved version.

Invalid proposals explain the failed rules and offer the last valid version as an alternative.

## Scoring

Weights are editable in `config/settings.toml` and must sum to 1.0 for each group.

### Skill relevance

- Recency: linear decay over five years from last used, with an unknown-date fallback.
- Proficiency: learning 0.45, working 0.75, strong 1.0, unset 0.25.
- Evidence: job 1.0, project 0.8, lab 0.65, certification 0.55, coursework 0.45.
- Demand: normalized count of that skill across saved job descriptions.

Default weights are recency 30%, proficiency 25%, evidence 30%, and demand 15%.

### Job match

The overall score is the sum of these weighted components:

| Component | Default weight |
| --- | ---: |
| Required skills and frameworks | 30% |
| Preferred skills | 10% |
| Evidence strength | 12% |
| Skill recency | 8% |
| Experience | 10% |
| Education | 5% |
| Certifications | 5% |
| Domain | 5% |
| Tools | 15% |

Experience uses non-overlapping months from master roles. Bullet selection uses the same skill relevance scores as job matching. Clearance, US citizenship, unusually high years requirements, and onsite or hybrid rules appear as separate hard flags rather than being hidden inside the number.

## Page and writing rules

Role limits are configured with `render.role_policies`. Policies match title and company substrings and define minimum and maximum bullets. Selection starts with all grounded content, applies role caps, and trims in this order:

1. Project and lab content
2. An optional fourth IT Support bullet when that policy applies
3. Lower-relevance skill lines
4. Other optional role bullets above their floors
5. Education details and summary

If the configured rules cannot fit truthfully, export fails with an explanation. It does not invent filler or squeeze the layout.

Line measurement resolves actual font files and uses the DOCX page width, margins, indentation, font, and size. PDF layout extraction verifies the final line count. Every export also checks strong openings, repeated role verbs, sentence patterns, banned phrases, dropped source metrics, dropped source tools, and bold terms.

## The no-invention guarantee

Every master item has a stable `source_id`. Tailored bullets retain their source ID. Database skills must be eligible before placement. Fact validation rejects new or missing numbers and new or missing source tools. Replacement bullets must come from the same master role or project. Chat can propose only four allowlisted operations: replace bullet, rewrite bullet, reorder skill, and set skill line.

The app also strips hidden job-description markup and limits extracted requirements to short terms literally present in the posting.

## Tests and validation

```sh
uv run pytest
uv run ruff check .
for file in ui/js/*.js ui/js/screens/*.js; do node --check "$file" || exit 1; done
uv run python tools/quality_review.py
uv run python tools/browser_review.py
uv run tailor golden
```

The browser review uses sanitized data and exercises every screen, inline editing, chat approval, and desktop and mobile layouts. The quality review runs SOC, GRC, and IT samples and writes final images plus `docs/quality-review.md`.

The real-resume golden test is opt-in because it needs your licensed resume fonts:

```sh
TAILOR_REAL_RESUME_TESTS=1 uv run pytest tests/test_golden.py
```

On macOS, Calibri normally comes with Microsoft Office. Install it before running real-resume PDF validation. Portable tests use Carlito with synthetic documents.

## Screenshots

All screenshots use sanitized synthetic data.

### Master resume

![Master resume](docs/screenshots/master.png)

### Skills

![Skills](docs/screenshots/skills.png)

### New application

![New application](docs/screenshots/new.png)

### Jobs

![Jobs](docs/screenshots/jobs.png)

### History

![History](docs/screenshots/history.png)

### Fit and Gaps

![Fit and Gaps](docs/screenshots/fit.png)

### Review bullets

![Review bullets](docs/screenshots/review.png)

### Export and edit

![Export and edit](docs/screenshots/export.png)

### Mobile export and edit

![Mobile export and edit](docs/screenshots/export-mobile.png)

## Development status

`docs/PROGRESS.md` records each v2 phase, branch, decision, test result, and remaining limitation. `docs/quality-review.md` contains the three sample critiques and final page images.

## Credit

This project started from [Customize-Resume](https://github.com/sanketmuchhala/Customize-Resume) by Sanket Muchhala. The original browser app is kept in `legacy/`.
