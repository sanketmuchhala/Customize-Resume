# Resume Tailor: notes for Claude

Tailors a master resume to a job description without inventing anything. Python 3.11 backend
(`tailor/`, FastAPI) with a vanilla JS UI (`ui/`). `legacy/` is the old browser app: never edit it.

## Invariants (non-negotiable)
- **Never invent.** Every bullet, number, date, tool, skill, employer and certification must trace to
  `data/master/master_resume.json` or a proven skill in the Skills database. Every model output goes
  through `tailor/validate/facts.py::check_facts` (plus `validate/lint.py::check_outcomes`) and is
  discarded if it fails. Fix hints and quality suggestions may ask for verified scope; they never
  propose numbers.
- **The master resume is read-only** to tailoring, scoring and layout. Per-application choices
  (template, design tokens, section order, hidden bullets) live in the run's `TailoredResume`, which
  is snapshotted in `data/tailor.db` (`VersionRow`, `HistoryRow`).
- **Pruning needs consent.** Nothing is hidden or deleted without an explicit user action, except the
  existing content-only fit loop in `render/fit.py`, which reports what it left out.
- **Three separate scores.** Layer A (resume quality) never takes a JD as input; Layer B (JD match,
  `pipeline/score.py`) is JD-specific; Layer C (ATS parse audit) is Pass/Warn/Fail checks plus raw
  extracted text, never a percentage. Each has its own UI card.
- **`master_fidelity` keeps its rule:** the docx pipeline never changes fonts, margins or spacing to
  fit. Spacing steps apply only to the HTML templates.
- **Database changes are additive.** There are no migrations: add new tables or new fields inside the
  JSON columns, never new columns on existing tables (`create_all` will not add them to an old DB).
- **Public repo.** Never commit `data/`, `*.db`, `.env`, a real resume or generated output
  (`tests/test_repo_hygiene.py` checks). Use the fictional fixtures in `tests/fixtures/` and `samples/`.

## Commands
```sh
uv sync                      # dependencies
uv run pytest -q             # tests (slow ones need LibreOffice; marked `libreoffice`)
uv run ruff check            # lint
uv run tailor doctor         # LibreOffice, fonts, API key, master resume
uv run tailor golden         # render the master untailored and compare with the original
uv run tailor serve --open   # the app on http://127.0.0.1:8765/
./run.sh                     # install, check and start
```

## Architecture
- `pipeline/run.py`: `analyze()` (JD -> requirements via `extract`, match via `match.Matcher`,
  skill placement, `score.score_match`), `rewrite()` (LLM rephrase, validated, bolded).
- `render/`: `docx_render.py` (docxtpl from `data/master/template/`), `pdf.py` (LibreOffice),
  `measure.py` (page fill from the PDF with pdfium), `fit.py` (content-only fit loop),
  `linefit.py` (bullet line lengths from real font metrics), `clean.py` (docx audit), `golden.py`.
- `validate/`: `facts.py` (never-invent check), `lint.py` + `config/lint.toml` (writing rules),
  `bold.py`, `lexicon.py`.
- `edits.py` + `history.py`: inline edits, chat proposals, undo/redo, versions.
- `db.py`: SQLAlchemy models (skills, JD demand, jobs, versions, history) in `data/tailor.db`.
- Config: `config/settings.toml` (paths, LLM, budget, scoring), `config/lint.toml`.
- Work in progress (see `docs/next-phase-blueprint.md`, `docs/PROGRESS.md`): `design.py`,
  `rubric.py` + `config/rubric.yaml`, `scoring/quality.py` (Layer A), `scoring/ats_audit.py` (Layer C).

## Workflow
- Work on a branch in `.worktrees/`; one phase at a time; `pytest` + `ruff` green before each commit;
  small commits; stop for review after each phase.
