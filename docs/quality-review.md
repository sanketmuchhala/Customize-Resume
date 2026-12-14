# Quality review (Phase 9)

How the writing was checked, what a recruiter-style read of the output found, and
what changed because of it. Reviews run on the owner's real resume stay in
`data/quality/` (never committed); the examples below are written in the same
shape but use made-up text.

## How to run it

```
uv run tailor quality                     # every samples/*.txt
uv run tailor quality samples/soc_analyst_jd.txt --out data/quality/try1
```

For each sample posting it runs the whole pipeline exactly as the app does
(extract, match, place skills, select, rewrite, export with the fit loop), saves
every PDF page as a PNG, and writes:

- `report.md`: every line before and after, its opening verb, bold terms, notes,
  and a count of each problem below.
- `summary.md`: one row per sample.

The pages are then read like a recruiter would: does each line say something
specific, start with a real action, read cleanly, and claim nothing new?

Samples: `soc_analyst_jd.txt` (SOC analyst), `grc_analyst_jd.txt` (GRC analyst),
`it_sysadmin_jd.txt` (IT / systems administration). All three companies are
fictional.

## Rules the rewrite must pass

Every model rewrite is checked in code; a failing line is sent back once with the
reasons, and if it still fails the master wording is kept. The same checks run on
edits made on the Export page (style-only rules are warnings there).

| Rule | Check | Where |
|---|---|---|
| No new facts: numbers, dates, tools, names | `new_number`, `new_date`, `new_term` | `validate/facts.py` |
| No result that the master line does not state ("ensuring ...", "reducing ...") | `new_outcome`, word forms matched by stem | `validate/lint.py`, `outcome_words` in `config/lint.toml` |
| Specific opening verb; never "Used", "Worked on", "Helped", "Responsible for" | `weak_verb` | `weak_verbs` in `config/lint.toml` |
| No verb repeated within a role; at most 2 bullets per verb overall | `repeated_verb`, `overused_verb` | `[variety]` |
| No repeated sentence shape across a role | `same_pattern` (warning) | `[variety]` |
| No banned phrases, buzzwords, em or en dashes | `banned_phrase`, `buzzword`, `banned_char` | `config/lint.toml` |
| A line never says the same thing twice | `repeated_phrase` | `validate/lint.py` |
| Parallel grammar ("Configured X and monitored Y") | `mixed_tense` | `validate/lint.py` |
| Bold only on skills (master skills lines or proven Skills-page skills), at most 2 per bullet | `bold_candidates` | `pipeline/run.py`, `[bold]` |
| Lines are 1 full line, or 2 with a last line of at least 60% | `too_long`, `widow` (warnings after retries) | `render/linefit.py` |

## Findings and fixes

### Round 1

| Found on the page | Example (made up) | Fix |
|---|---|---|
| Padding by repetition: asked to lengthen a short line, the model repeated a phrase already in it | "Rotated backups for the file servers, testing restores of the backups for the file servers." | New `repeated_phrase` check (an added repeat of 2 to 6 words fails); prompt: never repeat a word group to make a line longer |
| Broken parallel grammar | "Inspected HTTP flows during testing, and validating TLS settings" | New `mixed_tense` check; prompt gives the two correct shapes |
| A master line with a buzzword won the line-length tiebreak | Master "Utilized Ansible ..." kept over a clean rewrite that was only too long | Bug fix: the master text competes on length only if it passes the writing checks itself (regression test in `tests/test_linefit.py`) |
| A third "Built" | Same cause as above | Same fix |

Checked and fine: every result word on the pages ("reduce", "eliminate",
"streamline") was already in its master line; bold appeared only on skills and
never more than twice in a line; no banned phrases or dashes.

### Round 2

The model service dropped requests during the run (one sample got no rewrites at
all), so the round was discarded. The code reports this in the audit
(`llm_errors`) and keeps the master text, which is the safe outcome.

### Round 3

| Sample | Rewritten | Weak | Repeats | Style | Invented | Bold | Line rule |
|---|---|---|---|---|---|---|---|
| SOC analyst | 19 / 25 | 0 | 0 | 0 | 0 | 0 | 2 flagged |
| GRC analyst | 17 / 25 | 0 | 0 | 0 | 0 | 0 | 3 flagged |
| IT / sysadmin | 15 / 25 | 0 | 0 | 0 | 0 | 0 | 2 flagged |

Reading the pages found one more pattern the checks cannot see: when shortening,
the model sometimes cut meaning or grammar instead of filler ("Wrote backup
script with retries" for "Wrote a backup script with exponential retry
handling"), or paired a verb with the wrong object ("Assessed risk register"). The prompt (rewrite-v5) now says to cut filler words
only, keep what a thing is or does, keep articles, and fit the verb to its object.

### Round 4

The first attempt lost the model service on two samples (no rewrites, kept as
master), so those two were run again; the table is the fair run.

| Sample | Rewritten | Weak | Repeats | Style | Invented | Bold | Line rule |
|---|---|---|---|---|---|---|---|
| SOC analyst | 20 / 25 | 0 | 0 | 0 | 0 | 0 | 1 flagged |
| GRC analyst | 15 / 25 | 0 | 0 | 0 | 0 | 0 | 4 flagged |
| IT / sysadmin | 14 / 25 | 0 | 1 | 0 | 0 | 0 | 2 flagged |

Both round 3 problems are gone on the pages: shortened lines keep what a thing is
("a backup script with exponential retry handling" stays whole) and verbs fit
their objects ("Maintained a risk register").

Left as known, minor issues:

- "Keep articles" sometimes adds one that reads oddly ("Patched the
  printers"). Harmless, and easy to fix on the Export page.
- A list can lose its last "and" when shortened ("servers, printers, laptops").
- The one repeat above is a third "Built": a line that failed the line rule fell
  back to its master wording, which also starts with "Built". The fallback keeps
  the master text on purpose (it is always true); the verb count is shown in
  Review.

## What a person should still check

- Lines flagged by the line rule (2 or 3 per resume) are shown in Review with the
  measured target; they are still accurate, just not a perfect fit.
- The checks cannot judge emphasis: whether the most relevant line of a role is
  first. Reorder on the Export page if needed (Edit tab, or ask the chat).
