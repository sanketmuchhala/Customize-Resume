# v2 comparison: `feature/v2-harshil` vs `main` (Sanket's v2)

Two separate v2 builds were made from the same starting point (`71e8934`) and the same phase plan. This page compares them head to head. Date: 2026-12-17.

## How it was tested

- Same resume (Harshil's two-page master .docx), same model (`nvidia/nemotron-3.5-super-vl:free`), same three fictional postings from `samples/` (SOC Analyst, GRC Analyst, Systems Administrator I), run with `tailor run` in each version.
- Each version used its own default settings: main exports exactly one page with one-line bullets (built around Sanket's resume); this branch exports up to two pages with bullets of 1 or 2 lines (built around Harshil's resume).
- Both test suites and ruff were run on the same Windows machine, which has Calibri installed.

## Results per posting

| | SOC Analyst | GRC Analyst | Sysadmin |
| --- | --- | --- | --- |
| **Items dropped to fit** (harshil / main) | 0 / 21 | 0 / 20 | 0 / 20 |
| **Bullets rewritten** (harshil / main) | 20 / 4 | 15 / 1 | 14 / 1 |
| **Bullets left as the original** (harshil / main) | 0 / 23 | 2 / 26 | 3 / 26 |
| **Line rule broken** (harshil / main) | 3 of 24 / 12 bullets | 4 of 24 / 12+ bullets | 2 of 24 / 12+ bullets |
| **Writing-quality check** (harshil / main) | pass / fail | pass / fail | pass / fail |
| **No-invention, layout, metadata checks** | both pass | both pass | both pass |

To reach one page, main dropped every project and most skills lines. Its strict checks also turned down almost every rewrite, so the model kept the original text.

## Scorecard (out of 10)

| Criterion | harshil | main |
| --- | ---: | ---: |
| Content kept on this resume | 9 | 3 |
| Line fit | 8 | 2 |
| Rewriting actually happens | 8 | 2 |
| Writing quality of output | 9 | 4 |
| No-invention and safety checks | 10 | 10 |
| Tests and lint (277 pass vs 168 pass, 1 skipped; golden runs on the real resume here only) | 9 | 8 |
| Features (nearly identical; closest-valid alternative, `quality` and `linefit` here; role policies and browser review there) | 9 | 8 |
| Configurability and tooling | 7 | 9 |
| Documentation | 8 | 9 |
| **Total (out of 90)** | **77** | **55** |

## Verdict

For Harshil's resume, `feature/v2-harshil` is clearly better: it keeps all content on two pages, really rewrites the bullets and passes its writing checks. Main's weak results come mostly from its one-page, one-line design, which suits Sanket's resume rather than this one. So this is a fit-for-purpose verdict, not a verdict on code quality.

## Worth bringing over from main

- `render.role_policies`: role bullet limits matched by title and company, set in config.
- `tools/browser_review.py`: automated screenshots of every screen, plus page-error and overflow checks.
- The later main fixes: body headers, inline links and mixed bold rendered as written; inline editing and version recovery polish.

## What was combined (2026-12-18)

This branch is the base. From main it now has:

- Main's body-header and verbatim-line rendering fix (`00b253f`, cherry-picked with Sanket as author). It covers resumes with the name and contact line in the body, plus separators, links and mixed bold kept as written. Without it a resume laid out like Sanket's lost its name and contact line.
- Role bullet limits matched by title and company (main's `render.role_policies`), as optional `title` / `company` keys on `[budget] roles`. Position still works.
- The browser review (`tools/browser_review.py`), adapted to this app. On its first run it found two mobile bugs, now fixed: the Export page never collapsed to one column, and line edit boxes cut off wrapped text.

Not brought over: main's one-line bullet rule, summary trimming and pinned lines. These matter mostly for a one-page resume with a summary paragraph. For one page here, set `[budget] max_pages = 1` and lower `min_pages`.
