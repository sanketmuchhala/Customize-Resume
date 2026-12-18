# Resume Tailor

A local web app that tailors a master resume to a job description and exports a matching .docx and .pdf.

The main rule: it never invents anything. Every line, number, tool, skill and certification in the output comes from your master resume or from a skill you proved on the Skills page. The output looks exactly like your own resume, because it is rendered through your own .docx: same fonts, sizes, spacing, tab stops, bullets and header. Only the text changes.

## What it does

- **Match score.** Reads a job description (pasted, or from a link), pulls out required and preferred skills, years, degree and hard requirements (clearance, citizenship, work setup), and scores how well you match, 0 to 100, with the top strengths and gaps.
- **Skills database.** Every skill you can list, with where it is proven on your resume. Skills the posting asks for are placed on your skills lines automatically; ones you don't have are shown as gaps, never added.
- **Tailored bullets.** The most relevant lines are chosen per role and reworded toward the posting. Each rewrite is checked in code before it is used: no new numbers, dates, tools or results; a specific opening verb; no repeats, buzzwords or dashes. Each bullet is measured with your resume's own font so it fills 1 or 2 full lines.
- **Page fit.** Fills 1.5 to 2 pages with your most relevant content, never by changing fonts or margins.
- **Jobs dashboard.** Paste many job links at once (Greenhouse, Lever, Ashby, Workday, SmartRecruiters, most career pages). They are read and scored in the background; tailor and download them one by one or as a zip. Sites that need a login (LinkedIn, Indeed) are marked "needs paste".
- **Edit with a live preview.** Change lines by hand or ask the chat ("move the Nessus line up", "shorten the second bullet"). Every change goes through the same checks; a change that would add something new is refused with the closest version that passes. Undo, redo, snapshots, and export from any version.

![Export screen with the PDF preview](docs/screenshots/export.png)

## What you need

- **Windows, macOS or Linux** with Python 3.12+ (the start script installs it for you through [uv](https://docs.astral.sh/uv/))
- **LibreOffice** to make the PDF. Windows: `winget install TheDocumentFoundation.LibreOffice`. macOS: `brew install --cask libreoffice`. Linux: `sudo apt install libreoffice-writer`.
- **The fonts your resume uses**, installed on the computer. The app checks this and stops with the font's name if one is missing, instead of quietly swapping in another.
- **An OpenRouter API key** from <https://openrouter.ai/keys>. Free models work.
- **Your resume as a .docx**

## Setup

1. Clone the repo and open a terminal in it.
2. Put your resume at `data/master/` (for example `data/master/My_Resume.docx`) and set its name in `config/settings.toml` under `master_docx`. You can also upload it from the app later.
3. Start the app:

   **Windows (PowerShell)**

   ```powershell
   .\run.ps1
   ```

   If PowerShell refuses to run scripts: `powershell -ExecutionPolicy Bypass -File .\run.ps1`

   **macOS / Linux**

   ```sh
   ./run.sh
   ```

The script installs uv and the dependencies if needed, creates `.env` from `.env.example` on the first run, checks LibreOffice, your fonts, the API key and the resume, then starts the app and opens <http://127.0.0.1:8765/> in your browser.

On the first run, open `.env`, paste your key after `OPENROUTER_API_KEY=`, and run the script again.

To check the setup without starting anything: `uv run tailor doctor`.

`data/` and `.env` are git-ignored. Your resume, runs and key never leave your computer except for the text sent to OpenRouter for analysis and rewriting.

## Using it

**1. Master resume.** Import your .docx once. The app shows what it parsed (counts per section and the first words of each bullet) so you can check that every bullet sits under the right role. Fix facts here; this is the only source of content.

![Master resume](docs/screenshots/master.png)

**2. Skills.** The import fills this page from your skills lines and bullets. A skill is *proven* when a bullet, project or certification shows it, or when you set a proficiency. Add more by hand, or press Discover to have the model suggest skills your bullets already show (each with its evidence; nothing is added until you approve it). Unproven skills never go on a resume.

![Skills](docs/screenshots/skills.png)

**3. New application.** Paste a job description with the company and role, or switch to "Job links" and paste links, one per line.

![New application](docs/screenshots/new.png)

**4. Match and skills.** Your match score with its breakdown, hard requirements shown apart from the score, top strengths and gaps, and the skills placed on your skills lines for this job. A gap has an "Add to my skills" button; an added skill is placed on later resumes once it is proven.

![Match and skills](docs/screenshots/fit.png)

**5. Review bullets.** Your master text sits next to the tailored text with the changes highlighted and the measured line length. Accept, edit or revert each one.

![Review bullets](docs/screenshots/review.png)

**6. Export.** A live preview of the real PDF on the left; on the right, tabs to edit lines and skills, chat, browse history and versions, and download. Export renders your .docx, converts it to PDF with LibreOffice, fits it to the page budget and runs the checks: same layout as the original, no invented content, no empty bullets, no em dashes, no heading stranded at the bottom of a page, fonts embedded. Files are named like `Your_Name_Resume_Company.pdf`. (The demo resume in these pictures is short, so its page-fill check fails.)

![Export](docs/screenshots/export.png)

**Jobs.** Every application is a job with its own score, resume, history and versions. Search, filter and sort; tailor several at once; download selected or all PDFs as a zip.

![Jobs](docs/screenshots/jobs.png)

## How the match score works

The score is 0 to 100, from four parts. A part the posting says nothing about (no years, no degree) is left out and the others are re-weighted.

| Part | Weight | What counts |
|---|---|---|
| Required skills | 50% | Each required term your resume shows earns 0.6, plus up to 0.4 for how well it is proven |
| Preferred skills | 15% | The same, for "nice to have" terms |
| Experience | 20% | Your years from role dates (internships count half) against the years asked |
| Education | 15% | Your degree against the one asked |

How strongly a skill is proven depends on its best evidence (a job counts more than coursework), your proficiency, and recency (a skill last used 6 years ago counts half, never below half). Terms that many of your saved postings ask for rank higher among strengths and gaps.

Verdicts: Strong match 75+, Good match 60+, Stretch 45+, otherwise Long shot. A hard requirement you do not meet (clearance, citizenship, work setup, years, degree) makes it a long shot whatever the score. All weights are in `config/settings.toml` under `[scoring]`; the math is in `tailor/pipeline/score.py`.

## Why it never invents anything

- The model only rewords lines from your master resume. Every rewrite is compared with its master line in code: a new number, date, tool, name or result (a "reducing ..." the master line does not say) fails, and the master wording is kept.
- Skills come only from your master skills lines or proven skills on the Skills page. A posting's term you do not have is shown as a gap.
- Job postings, including pages read from links, are treated as untrusted text: the model only extracts requirements from them, and the rewriter is given only the matched skill terms, never the posting text.
- Your own edits and the chat go through the same checks.
- The export audit lists every check and every line that kept its master wording.

How the writing checks were tuned on real postings: [docs/quality-review.md](docs/quality-review.md).

## Command line

```sh
uv run tailor serve --open          # start the app
uv run tailor doctor                # check LibreOffice, fonts, key, resume
uv run tailor import                # import data/master/*.docx and print what was parsed
uv run tailor summary               # print the parsed summary of the saved master
uv run tailor run samples/soc_analyst_jd.txt --company "Harborline Health" --role "SOC Analyst"
uv run tailor golden                # render the untailored master and compare it to the original, page by page
uv run tailor linefit               # measure bullet line lengths with your resume's fonts
uv run tailor quality               # run the sample postings end to end and write a writing-quality report
uv run tailor check-llm             # check the API key and the model
```

The app keeps its database (skills, jobs, versions, edit history) in `data/tailor.db`.

`tailor golden` needs `pdftoppm` from Poppler (Windows: `winget install oschwartz10612.Poppler`; macOS: `brew install poppler`; Linux: `sudo apt install poppler-utils`). It writes side-by-side images to `data/golden/`.

## How the output matches your resume

The app builds a template from your .docx once (cached under `data/master/template/`):

- Section headings and their content are left-aligned; the name and contact block stays centered.
- Every paragraph of the original stays a paragraph with its own properties. Text is swapped in run by run, so bold labels, italic dates, right-aligned tab stops and bullet numbering stay as they were.
- Bold keywords are runs inside the original formatting, not new styles.
- A few things that only Word handles are normalized first, so LibreOffice lays the page out the way Word does. For example, a row of default tabs becomes one right tab stop at the text width.
- The golden test renders your master without changes and compares it to the original: the text must match and each page must be within 0.2% of the original's pixels at 150 dpi.

## Tests

```sh
uv run pytest
```

Tests that need LibreOffice are skipped when it is not installed. The golden test on your own resume is skipped when `data/master/` is empty; a synthetic resume (Alex Rivera, used in the screenshots) is always tested.

To check every screen in a real browser (Chromium), with the synthetic resume and a fake model:

```sh
uv run python -m tools.browser_review          # screenshots in data/quality/browser/
uv run python -m tools.browser_review --docs   # refresh the pictures in this README
```

It opens every screen and every Export tab, in dark mode and at phone width, and fails on a JavaScript error, a server error or a page wider than the window.

## Credit

This project started from [Customize-Resume](https://github.com/sanketmuchhala/Customize-Resume) by Sanket Muchhala. His original browser app is kept unchanged in `legacy/`. The four-step flow used here (analyze, strategize, apply, validate) and the resume JSON shape come from his work.
