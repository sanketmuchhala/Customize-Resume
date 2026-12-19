# Dynamic Formatting, Template Architecture, and Resume Scoring Blueprint for Customize-Resume

**Status:** Proposed next phase after Resume Tailor v2  
**Prepared:** December 18, 2026  
**Scope:** Selectable 1-page and 2-page output, switchable templates, transparent resume diagnostics, and synchronized PDF/DOCX exports.

## Overview

Turning Customize-Resume into a dynamic resume platform works best as three targeted upgrades layered onto its existing strict anti-fabrication foundation:

1. **Separate content from layout.** Introduce a validated Resume JSON schema and a style-token contract feeding six templates with explicit ATS risk labels and synchronized PDF/DOCX exports.
2. **Replace the fixed page budget.** Replace the documented 1.5–2 page target with a five-stage page-fit loop (Stages 0–4): true rendered-height measurement, safe spacing floors, content-locked line tightening, human-approved pruning, and a final fragmentation/parse audit.
3. **Keep three diagnostics distinct.** Add a JD-agnostic Resume Quality Score (0–100), upgrade the JD Match Score with transparent dynamic weighting, and expose a plain-code ATS Parse Audit with raw extracted text rather than claiming a universal “ATS score.”

The supplied late-2026 market research describes subscription platforms trading off diagnostic clarity, factual rigor, and pricing transparency. Reported examples include an unsupported programming language inserted during Jobright AI tailoring, Rezi score changes after adding a JD, missed multi-column problems, and TXT-only free downloads from Resume.io. These reports motivate explicit regression cases; they do not establish overall failure rates.

A local-first Customize-Resume can differentiate through offline deterministic checks, blocked unsupported edits, unrestricted local exports, and inspectable parser output. OpenRouter remains optional for rewriting and semantic suggestions; deterministic scoring and parse audits should not require inference.

## Evidence boundaries and local verification

This document organizes the supplied research into an implementation blueprint. External prices, reviews, proprietary-product behavior, repository capabilities, and vendor statistics below are carried forward as reported research, not independently verified during this documentation change. Verify primary sources and checkout screens before publishing market comparisons or making product claims.

Three boundaries govern interpretation:

1. **Research baseline versus this checkout.** The supplied research reported that direct retrieval of the GitHub file tree, commit log, and issues was blocked, so it relied on [the public documentation](https://sanketmuchhala.com/Customize-Resume/). This local checkout is readable. Its [README](../README.md), [completed v2 progress log](PROGRESS.md), and relevant source files provide a stronger implementation baseline here. Do not infer current remote issues or commit history from the supplied research.
2. **Proprietary algorithms stay proprietary.** Resume Worded, Jobright AI, and commercial ATS vendors do not publish their exact weights or matching algorithms. Every proposed score weight, threshold, and CSS bound in this document is a transparent engineering starting point, not a recovered vendor constant.
3. **Vendor evidence has limits.** Circulating ATS failure percentages, recruiter timing rules, vendor tests, and resume-length simulations are not equivalent to peer-reviewed audits or universal ATS behavior. Treat them as hypotheses and usability guidance; validate exported artifacts directly.

The original research also described the author's public profile and repository count. Those details do not affect the implementation baseline and should be rechecked before reuse.

## 1. Customize-Resume baseline and gap analysis

### Two implementations

The project contains two distinct implementations:

- **Original browser app:** Preserved in `legacy/`, establishing the analyze → strategize → apply → validate workflow and original Resume JSON shape.
- **Current local application:** Resume Tailor / Customize-Resume, using Python, SQLite, LibreOffice, and OpenRouter.

If extending `legacy/`, scoring heuristics, design tokens, and HTML/CSS print rendering can run client-side. SQLite, LibreOffice, and Poppler integration belongs to the local Python application.

### Current capabilities

The local application already provides:

- Python 3.12+, managed through `uv`.
- SQLite state at `data/tailor.db`.
- Native DOCX rendering and LibreOffice PDF conversion.
- OpenRouter integration, including support for free models.
- Poppler `pdftoppm` pixel comparisons for golden rendering checks.
- `pytest` and a Chromium review suite through `tools.browser_review`.
- CLI commands: `serve --open`, `doctor`, `import`, `summary`, `run`, `golden`, `linefit`, `quality`, and `check-llm`.
- Bulk job URL intake for Greenhouse, Lever, Ashby, Workday, and SmartRecruiters; login-bound sites such as LinkedIn and Indeed require pasted text.
- DOCX, PDF, and batch ZIP exports, with filenames such as `Your_Name_Resume_Company.pdf`.
- A “Never Invents Anything” policy backed by code validation and a manually approved Skills Database.
- Normalization of Word default-tab rows into a single right-aligned tab stop for LibreOffice parity.
- Font-metric bullet measurement to fit one or two clean lines.

### Existing foundations to extend

Two proposed capabilities already have working foundations:

- [`tailor/render/measure.py`](../tailor/render/measure.py) reads PDF character boxes with `pypdfium2` and reports actual last-page fill. Extend this measurement for selectable targets and template-aware geometry rather than introducing rendered measurement from scratch.
- [`tailor/pipeline/score.py`](../tailor/pipeline/score.py) already excludes absent JD categories and reweights active ones. Preserve that behavior while introducing a separately versioned expanded rubric.

The current documented match weights are Required Skills 50%, Preferred Skills 15%, Experience 20%, and Education 15%. Hard requirements are reported separately and can change the verdict regardless of the numeric score. The proposed alternative weights in Section 4 are a future scoring profile, not the current implementation.

| Capability | Current documented state | Next-phase target | Architectural gap |
|---|---|---|---|
| Template selection | One template generated from the uploaded master DOCX, cached in `data/master/template/` | Selectable formats and multiple templates | Canonical content schema and style-token abstraction independent of one DOCX shell |
| Page length | Fixed 1.5–2 page budget without changing margins or font sizes; PDF fill already measured | Explicit 1-page, 2-page, and Auto selection | Template-aware fit policy, safe density floors, content-locked tightening, and approved pruning |
| Quality scoring | JD-specific 0–100 Match Score covering skills, experience, education, and hard requirements | Separate writing, impact, brevity, style, and parsing diagnostics | JD-agnostic rubric, stable line-level attribution, instant deterministic rescoring |
| Export and ATS fidelity | DOCX/PDF/ZIP; empty-bullet, stranded-heading, and embedded-font checks | Dual exports across diverse templates | Raw PDF extraction inspection, DOCX XML-order audit, per-template risk labels, optional source attachment |
| Factual safety | Code validation and proven Skills Database | Same protection across all new rewriting and condensing | Every auto-fit rewrite and actionable quality suggestion must pass provenance validation |

## 2. Jobright AI: features, pricing, and reported failure modes

### Positioning and discovery

The supplied research describes Jobright primarily as a US-focused AI job-search assistant with resume tools rather than a dedicated resume builder. Reported features include:

- More than 8 million aggregated listings from LinkedIn, Indeed, and career pages, a vendor claim without an independent audit.
- A 0–100 job match score from an unpublished algorithm.
- Chrome autofill and an Orion AI copilot.
- A paywalled Hidden Jobs filter, with 5,360 roles shown in an August 2026 screenshot.
- Separate 30-minute recruiter coaching sessions priced at $69.99–$79.99.
- A US-only job feed, usable by candidates abroad applying to US roles.

### Resume tooling, templates, and exports

Jobright's reported editor focuses on improving an uploaded resume. Six narrow tools cover Resume–JD Matcher, ATS Resume Checker, Resume Rewriter, Resume Tailor, Resume Summary Generator, and Resume Bullet Point Generator. A separate Resume Maker page advertises a sub-three-minute Fast Mode and a 9.1/10 Quality Improvement Rating without an accompanying sample size or evaluation method.

| Template | Visual structure | Reported positioning or caution |
|---|---|---|
| Standard | Single column with familiar headings | Easy scanning of experience, education, and skills |
| Compact | Tighter vertical spacing | Longer histories; check readability before export |
| Centered | Centered section headings | Visual separation between sections |
| Structured | Left-aligned section labels | Clear separation of work history, skills, and education |
| Split | Two columns | Inspect exported reading order |

The styles live inside the editor; the research reports no blank Word or Google Docs templates. PDF and DOCX downloads are metered. Jobright's reported export guidance advises following employer format instructions and checking both formats for displaced dates, missing bullets, non-selectable text, and clipping.

No explicit 1-page/2-page auto-fit switch or automated page-fill controller was documented in the supplied research. Compact spacing is the reported manual option for overflow.

### Pricing structure and arithmetic

The research reports public employer pricing of $499 per recruiter/month but no authoritative public job-seeker pricing page accessible to reviewers between August and November 2026. Reported prices vary:

- Jobity's August review describes conflicting $29.99 and $19.99 figures in Jobright's own blog.
- Scale.jobs lists Basic at $19.99/month and Pro at $39.99/month with a seven-day trial.
- The Register reported $30/month at launch in June 2025.
- An August 31, 2026 Jobity checkout screenshot and later reviews reportedly converge on Free and Turbo tiers with weekly, monthly, and quarterly billing.
- No annual plan was verified; an approximately $20/month annual claim remains unconfirmed.

| Reported plan, Aug–Oct 2026 | Billed price | Monthly comparison | Illustrative 12-week cost | Allowances and notes |
|---|---|---|---|---|
| Free | $0 | $0 | $0 | Two tailored resumes, two cover letters, four autofills daily; midnight reset, no rollover; matching feed |
| Turbo Weekly | $17.99/week | $71.96 per four weeks; about $77.96/month annualized (`17.99 × 52 / 12`) | $215.88 (`12 × 17.99`) | Highest sustained-search cost |
| Turbo Monthly | $39.99/month | Advertised against $49.99, “Save 20%” | $119.97 for three monthly charges | Reportedly removes daily tailoring caps; October 2026 check |
| Turbo Quarterly | $89.98/three months; some reviews say $89.99 | About $29.99/month; roughly 25% below monthly | $89.98–$89.99 | Advertised against $149.97, “Save 40%”; “Most Popular”; about $1.25/application at 72 applications |

Twelve weeks and three calendar months are different billing periods; the table compares illustrative purchase choices rather than identical durations.

### Sentiment and failure modes

Reported October–November 2026 Trustpilot sentiment was 4.8/5 across approximately 3,700–3,775 reviews, with users valuing time saved. Tests, forum posts, and low-rated reviews described the following risks. Anecdotes identify cases to test, not population failure rates or causal interview outcomes.

1. **Unsupported facts.** In Jobity's August 2026 test, a source resume listing JavaScript, Python, Java, TypeScript, C#, and SQL reportedly produced a tailored version containing Go. Jobity is a competing auto-apply vendor; its disclosed inputs and screenshots improve inspectability but do not remove that conflict. Reddit reports and a September Trustpilot review attributed to a hiring manager describe unsupported additions and repetitive phrasing. Customize-Resume must validate every condensed or rewritten bullet against evidence.
2. **Automation expectation gaps.** Despite auto-apply Agent marketing, Jobity's free-account test reportedly found the Agent waitlisted; some paying-user reports described similar access issues. This does not establish availability for every account. Reviewers generally describe browser autofill followed by manual review and submission, including wrong screening answers and incomplete runs. One unverified October reviewer claimed roughly 3.5% autofill coverage without a method or sample size.
3. **Pricing and billing opacity.** Login-gated prices, daily free limits, Hidden Jobs upsells, value complaints, and alleged duplicate charges appear in the supplied reports.
4. **Feed trust.** A “posted three minutes ago” badge reportedly corresponded to a posting more than an hour old. Jobright-branded LinkedIn listings drew skepticism on r/csMajors even when Apply linked to real employer pages.
5. **Application volume without proven outcomes.** One July 2026 r/cscareeradvice user reportedly described almost 100 applications over four months for one interview. Such reports cannot isolate tool effects, but support reviewing relevance and facts before scaling submissions.

## 3. Competitive landscape and open-source benchmarks

The supplied review found no platform combining dynamic 1-page/2-page fit, transparent parsing diagnostics, strict provenance checks, and selectable templates in one open tool. Treat that as the review's observation, not an exhaustive market guarantee.

### Commercial platforms

| Platform | Templates and formatting | Page-fit or length control | Scoring and tailoring | Reported exports and late-2026 pricing |
|---|---|---|---|---|
| Jobright AI | Standard, Compact, Centered, Structured, Split; no blank Word files | Manual Compact spacing; no documented auto-fit switch | Unpublished 0–100 job match, six AI tools, ATS checker | Metered PDF/DOCX; Free daily limits; Turbo $39.99/month, $89.98/quarter, $17.99/week |
| Teal | Free templates; premium templates and Advanced Design Mode in Teal+ | No automated 1–2 page fit documented | Job tracker, Chrome extension, five free keywords/basic analysis; advanced analysis in Teal+ | Unlimited free resumes; Teal+ about $29/month in reviews |
| Simplify | Classic, Minimalist, Accent, Modern | No automated auto-fit documented | Free ATS Readiness Score, keyword match, section fixes; paid tailoring, chat, Autopilot | Free PDF and supported DOCX; Simplify+ about $39.99/month in reviews |
| Huntr | Cedar, Maple, Aspen, Spruce, Hemlock, Bonsai, Classic; color options | No automated auto-fit documented | LinkedIn/PDF/DOCX import; unlimited base/tailored resumes; basic matching/scoring | Free PDF; try without signup |
| Kickresume | 40+ resume and 40+ cover-letter templates; fonts, colors, sizes, layouts | No automated auto-fit documented | GPT-4.1 writer; 20,000+ phrases for 3,200+ jobs; 1,500+ to 2,200+ samples depending on page; ATS checker | PDF/TXT; freemium; paid price not established here |
| Rezi | Upload converted to single-column Rezi format | No dynamic 1–2 page fit documented | Five-category 0–100 score; 90+ top band; Workday/Greenhouse/Lever autofill | Free: one resume and three PDFs; Pro $29/month, with $19/month on one blog, or $149 lifetime |
| Enhancv | Modern templates in paid editor | No automated auto-fit documented | 27 checks in seven categories, including red flags and bias language; checker without signup; above 80 described as mostly good | Free checker; seven-day free plan; Pro $69/quarter, with $16.66/month on one blog |
| Jobscan | Formatting flags rather than a full visual template suite | Formatting hygiene guidance | JD Match Rate; 75% target; hard/soft skills, LinkedIn tools, auto-apply credits | Two to five free monthly scans, sources conflict; $49.95/month or $89.95/quarter; one blog cites $29.98/month |
| Resume.io | Template builder | Not documented | Two-stage, 16-check percentage: general essentials, then optional JD match | Free TXT only; PDF/Word through $2.95 trial followed by $29.95/four weeks, or $49.95/quarter |
| Resume Worded | Review-first rather than a visual builder | Flags length, depth, and density relative to seniority | Score My Resume: 30+ checks, 0–100; 85+/90+ quality targets; Targeted Resume above 80; LinkedIn review | Free score/top issues; Pro $49/month, $99/quarter, $229/year |
| MagicBrushCV | Dense templates aimed at 8–15 years of engineering/clinical work | Live page physics for A4/Letter, 30% trailing-gap auto-flow, Content Lock, tick-box cuts | Page-break protection; PDF/DOCX upload up to 5 MB; no signup | Free scan/demo; paid tiers not established here |

Pricing reports include conflicting promotions. Verify checkout before setting commercial benchmarks.

Adjacent service models provide price context: Scale.jobs reportedly uses human assistants at $199–$1,099 one-time; TopResume sells human writing at $149–$699 with a 60-day interview guarantee; Atlas Career offers free unlimited DACH/worldwide matching and CV tailoring; Jobity reportedly charges $39/month, or about $33/month quarterly, for direct submission with locked records.

### Diagnostic comparison: evidence and limitations

A test published on tiiny.host used one intentionally flawed resume. It is useful for qualitative diagnostic comparisons, not statistical rankings:

| Tool | Reported result | Useful observation |
|---|---|---|
| Rezi | 29/50 | Detailed feedback; score rose 71 → 74 after a JD was added; awarded its converted layout 100/100 Format |
| Jobscan | 28/50 | Tight keyword calibration; flawed draft received a 32% match |
| Resume Worded | Printed as 27/50 | Published subscores of 8 specificity + 4 keyword + 3 formatting + 6 calibration + 8 actionability actually total 29/50; strong actionability, weaker keyword/format detection |
| Enhancv | 25/50 | Score fell 66 → 58 with JD; reportedly missed two-column defects and earned 1/10 on formatting detection |
| Teal | 21/50 | Less diagnostic depth in this test |
| Kickresume | 9/50 | Less diagnostic depth in this test |
| Resume Genius | 6/50 | Less diagnostic depth in this test |

HireAIScore separately grades public vendor-evidence transparency rather than resume output quality. The supplied research reports Rezi at 59/100 (F), with Enhancv ahead on six of seven criteria and tied on one, including Application Honesty (68 versus 55) and Effectiveness Evidence (52 versus 32). Do not combine these transparency grades with output-quality results.

### Open-source reference architectures

| Project | Stack and rendering | Templates and model | Pattern to study | Trade-off |
|---|---|---|---|---|
| Reactive Resume (`rxresu.me`) | Open-source web app; reported PDF, Word, JSON exports | 18 templates, including Azurill, Bronzor, Classic, Editorial, Mono; content survives swaps | Contact/text/headings/date audits; requirement evidence labels: Supported, Partly, No evidence | Form-driven UI less suited to bulk CLI/agent diffs |
| RenderCV (`rendercv/rendercv`) | Python CLI; YAML → Jinja2 → Typst → PDF | Pure content separated from theme/page/margin/color design; nine typed entry schemas; Pydantic and JSON Schema | Layout guardrails and promptfoo-evaluated agent skill | Typst output is PDF-only; reported web export limits; 16k+ stars was a research-time snapshot |
| Resume-Matcher (`srbhr/resume-matcher`) | Reported FastAPI/Python 3.14+, Next.js 16, SQLite or PostgreSQL, Playwright | Deedy, Modern Deedy, LaTeX-style, one/two-column layouts; seven also on Overleaf; drag-and-drop sections | Plain-code `services/ats.py` and `services/ats_parse/`; pdfminer raw text; MCP and Ollama integration | Chromium overhead; no native DOCX |
| Hammidu Resume (`ztickm/hammidu-resume`) | Bun web/CLI, three-node LangGraph agent; xebec-render HTML → PDF | Harvard serif; configurable order/font/line height/breaks; en/de/fr/ar headings; AJV validation | Optional embedded `resume.json` with FlateDecode round-trip restoration | One Harvard template in the reviewed version; multiple templates planned for v4 |
| FitPress (`saket0187/FitPress`) | FastAPI/React; optional `all-MiniLM-L6-v2` | Preserves uploaded single-column PDF fonts/layout; flags two columns | Transparent weighted JD score, dynamic reweighting, cap at 79 with two missing required skills; rewrites locked to line count | Text PDFs only |
| OpenResume | Open-source form → PDF | Three-step structured form with common formatting | Low-friction UI for nontechnical users | Less flexible than JSON/YAML for batch tailoring |
| `SVDileepKumar/ai_resume_analyzer` | Python analyzer | Parsing/dashboard patterns | `SCORE_DIVERGENCE_THRESHOLD = 30` for LLM/regex comparison | Needs local calibration |
| `hemgandhi13/ats_resume_analyzer` | Python analyzer | Section/bullet parsing | Section-aware weighting and `evidence.py` bullet ranking | Needs local calibration |
| `mmuthuselvam298/ai-resume-analyzer` | Python analyzer | Semantic and lexical scoring | Reported 35% skills / 30% semantic defaults; remaining 35% not itemized in the supplied excerpt | Do not infer a complete rubric from partial weights |

Together these references suggest four compatible patterns: RenderCV's data/design separation, Resume-Matcher's inspectable extraction, Hammidu's optional source round trip, and FitPress's transparent weighting. Check current code and licenses before adapting implementations.

## 4. Resume Worded-style scoring and diagnostic architecture

### Separate craftsmanship from job relevance

Resume Worded's reported model separates two questions:

- **Score My Resume:** General resume craftsmanship, independent of a job posting, on a 0–100 scale.
- **Targeted Resume:** Relevance to one posting; above 80 is described as a good match.

Public access descriptions conflict. A landing page reportedly promotes a free full review and score with unlimited re-reviews, while pricing guides and third-party reviews place complete line-level diagnostics, unlimited reviews, full Targeted Resume reports, and AutoFix in Pro. The reported Pro prices are $49/month, $99/quarter, and $229/year. Treat free access details as requiring verification.

### Observable checks and proprietary boundaries

Reported quality bands:

| Score | Band | Interpretation |
|---|---|---|
| 90–100 | Exceptional | Passes the advertised checks with little left to flag |
| 85–89 | Strong | Avoids common immediately visible recruiter issues |
| 80–84 | Solid | Readable structure with noticeable remaining issues |
| Below 80 | Needs Work | Prioritize bullets, verbs, and sections needing revision |

An older overview described three pillars: Impact, Brevity, and Style. Other pages mention 20+ checks; newer product descriptions reportedly advertise 30+ weighted checks in four observable groups:

1. **Impact and Quantified Achievements:** Measurable results, weak duty openers, accomplishment wording, tense, repeated verbs.
2. **Brevity, Wording, and Style:** Length/depth, bullet length, four-to-six bullets per role as a guideline, filler, clichés, passive voice, pronouns, spelling.
3. **Growth and Leadership Signals:** Leadership, teamwork, communication, analytical skills, initiative.
4. **ATS and Formatting:** Readability, date styles, punctuation, density, section/contact completeness, skills-table extraction.

The vendor reportedly weights checks by hiring-manager importance rather than averaging equally. Exact weights, penalty curves, and rule-versus-LLM boundaries are unpublished. Adding metrics can matter more than punctuation, but no proposed implementation should imply access to proprietary constants.

The useful UX pattern is exact attribution: a line such as “Responsible for coordinating cross-functional teams” can be flagged for a weak opener and absent result, with counters such as `24 lines read · 30+ checks run · 3 lines fixed`. Customize-Resume should make its own rule evaluations reproducible and explainable.

### Rubric comparison

| Platform | Scope | Categories/checks | Reported good threshold | Distinguishing pattern |
|---|---|---|---|---|
| Resume Worded | General quality plus separate JD relevance | Four groups, 30+ checks | Quality 85+/90+; relevance above 80 | Line attribution, seniority awareness, LinkedIn review |
| Jobscan | JD-specific | Hard/soft keywords, format, relevance | 75% Match Rate | Keyword gap calibration |
| Rezi | General plus optional JD | Content, Format, Optimization, Best Practices, Application Ready | 90+ | Granular drill-down; self-format bias is a risk |
| Enhancv | General plus JD | Seven categories, 27 checks | Above 80 | Explicit rejection of a universal ATS score |
| Resume.io | Essentials then optional JD | 16 checks | Percentage, cutoff not established here | Two-stage workflow |
| VMock | General SMART benchmarking | Impact, Presentation, Competencies | Institution-dependent, unverified | Peer benchmarks and competencies |
| FitPress | JD plus readability | Seven weighted components; 12 readability checks | 80+ strong; 79 cap with two missing required skills | Inspectable math and hard caps |

### Layer A: Resume Quality Score

**Contract:** A JD-agnostic 0–100 score for the master resume or a particular snapshot. Adding or replacing a JD must not change Layer A for identical content, layout, seniority settings, and rubric version.

Use the quality bands above as proposed product labels. Every deduction should produce a structured diagnostic:

```json
{
  "bullet_id": "role_1_bullet_2",
  "check_id": "impact.weak_opener",
  "category": "impact",
  "severity": "warning",
  "point_delta": -2,
  "reason": "The bullet starts with a duty phrase rather than a specific action.",
  "fix_hint": "Use an action supported by the source; preserve all factual claims."
}
```

The point delta is an illustrative proposed value. Use stable IDs for bullets and other document elements so a diagnostic can jump to the correct editor location after reordering. Clicking an issue should open that element; an edit should trigger immediate deterministic rescoring without an OpenRouter call.

### Layer B: JD Match Score

Keep hard-requirement checks for clearance, citizenship, work setup, and other explicit prerequisites separate from score arithmetic. Preserve existing missing-category reweighting and extend the breakdown transparently:

$$
\operatorname{MatchScore} = \operatorname{clip}\!\left(
  \sum_{i \in \mathcal{A}} \widetilde{w}_i S_i,\ 0,\ 100
\right),
\qquad
\widetilde{w}_i = \frac{w_i}{\sum_{j \in \mathcal{A}} w_j}.
$$

Here, `S_i` is a component score on a 0–100 scale, `w_i` is its base weight, and `A` contains only applicable components with usable evidence. Posting-dependent categories drop out when absent. If no category is applicable, report “insufficient JD information” instead of dividing by zero or inventing a match.

One proposed profile, adapted from the supplied FitPress research:

| Component | Base weight | Proposed behavior |
|---|---|---|
| Skills | 70% | Normalize aliases such as JS → JavaScript and K8s → Kubernetes; distinguish required from preferred |
| Requirement coverage | 10% | Lexical evidence first; optional `all-MiniLM-L6-v2` semantic comparison |
| Experience | 8% | Merge overlapping date spans; preserve existing internship policy |
| ATS readability | 7% | Local artifact checks only; expose contribution separately from Layer C |
| Non-skill keywords | 2% | Avoid double-counting skill terms |
| Title match | 2% | Evidence-based title relevance; never rewrite titles into unsupported roles |
| Education | 1% | Drop from active weights when the JD has no education requirement |

The readability component is an explicitly proposed compatibility choice. Keep the separate parse audit visible even if adopting it, and do not present the resulting Match Score as an ATS score.

An alternative starting point is 35% skills and 30% semantic similarity, inspired by the supplied analyzer excerpt. The remaining 35% must be explicitly designed and documented before that profile is usable.

Additional rules:

- Evidence inside experience bullets counts more than a bare skills tag.
- Two or more missing required technical skills cap the proposed match score at 79; display the uncapped result and cap reason.
- A failed hard requirement can change the verdict regardless of score, preserving existing behavior.
- If an optional LLM assessment differs from the deterministic score by 30 or more points, surface the disagreement rather than silently blending it. The supplied reference names this `SCORE_DIVERGENCE_THRESHOLD = 30`.
- Embedding similarity and LLM agreement are not proof that a candidate possesses a skill.
- Persist the rubric version and component contributions so changes remain explainable.

### Layer C: ATS Parse Audit

**Contract:** Pass / Warn / Fail for the exported artifact, accompanied by extracted text and exact findings. These are local audit statuses, not guarantees that any employer ATS will accept or rank a resume.

Use plain code to extract PDF text with pdfminer and inspect DOCX XML order independently. Display linear extracted text beside the rendered preview and flag:

- Missing or misplaced contact information, including header/footer-only details.
- Interleaved columns or missing sidebars.
- Mixed date styles and unusual headings.
- Decorative bullets and unreadable glyphs.
- Image-only or non-selectable documents.
- Excessive size, using 2.5 MB as a configurable compatibility warning threshold rather than a universal vendor limit.

Do not call this a universal “ATS score.” Expose the parser/tool version and audit limitations. Passing one extractor does not establish compatibility with every commercial parser.

### Proposed Quality Score rubric

These weights total 100 and are **engineering defaults**, not Resume Worded's constants. Keep them editable in a proposed `config/rubric.yaml`, with explicit entry, mid, senior, and executive profiles. If YAML is adopted, include its loader dependency; existing configuration currently uses TOML.

| Category | Weight | Checks | Detection | Seniority and anti-gaming policy |
|---|---|---|---|---|
| Impact and Quantified Achievements | 35 | Verified metrics: percentages, money, counts, latency/scale, ranges; weak duty openers; repeated openers, proposed threshold above two uses; tense; action/context/result structure | Regex, curated verbs, optional spaCy POS/tense; optional cached outcome assessment | Entry-level coursework/project scope counts; never suggest invented metrics; request verified scope instead |
| Brevity, Clarity, and Style | 25 | Fit against selected page target; bullet count and measured wraps; word count; filler, buzzwords, clichés, passive voice, pronouns, spelling | Font metrics, rendered layout, curated phrases, spellcheck | Broader bands for senior/staff two-page drafts; flag prose blocks exceeding three wrapped lines as a proposed heuristic |
| Growth and Competency Signals | 20 | Supported leadership, teamwork, communication, analytical work, initiative; title/scope progression | Competency lexicon; optional cached semantic rubric keyed by bullet hash | Entry: teamwork, analysis, initiative; senior/exec: leadership and strategic scope; absence of a keyword is not proof of absent ability |
| ATS Readability and Structural Hygiene | 20 | Reading order, body contact details, standard headings, consistent dates/bullets, selectable text, no stranded headings, font embedding, file size, no empty bullets | PDF extraction, OOXML inspection, Poppler/font checks | Severe extraction loss triggers a red alert and proposed cap of 40% of this category, at most 8/20; keep Layer C separate |

Proposed brevity heuristics:

- Four-to-six bullets per role is guidance, not a mandatory quota; retain existing per-role policy until explicitly migrated.
- Prefer one or two measured lines per bullet where meaning remains intact.
- Explore roughly 350–550 words for one page and 700–950 for two pages, widened from the supplied ResumeGo ranges of 350–500 and 700–850. Rendered readability takes precedence over word-count targets.
- Flag overflow beyond 1.02 page units in one-page mode and substantial unused space in two-page mode. The supplied rubric's “less than 1.50 trailing gap” wording is ambiguous; implement occupancy/gap checks using the explicit `F` bands in Section 5.
- Optional semantic suggestions must remain separate from the deterministic base score. Cache and version them; do not let stochastic calls create rescore jitter.

## 5. Dynamic page-fit engine and template system

### One page versus two pages

The supplied research cites a ResumeGo simulation, published by a resume-writing business rather than a peer-reviewed journal. It reportedly found participants 2.3 times more likely to prefer two-page resumes overall, 2.6 times for mid-level roles, and 2.9 times for managerial roles. Reported ratings were 8.6 versus 7.1, with nearly twice as much review time for two pages. The simulation used US Letter resumes with 350–500 words on one page and 700–850 on two, holding underlying experience comparable.

These results suggest testing readable, relevant detail rather than enforcing a one-page rule. They do not establish universal recruiter preferences or causal hiring outcomes. Practitioner guidance in the supplied research similarly places the main argument on page one and supporting evidence on page two. Page count alone should not be presented as an ATS ranking rule.

| Recommended target | Profile and content signals | Product behavior |
|---|---|---|
| One page | Under five years of relevant experience; recent graduate; career changer with limited directly relevant history; referral; draft with less than half a useful second page | Prefer concise evidence without cramming; explain why Auto recommends one page |
| Side-by-side comparison | Around five years, several relevant roles, or substantial technical projects | Show both previews; recommend two pages when one page would lose important proof or violate readability floors |
| Two pages | Seven or more relevant years; senior, technical, or clinical depth; about 700–850+ words of progressive evidence, potentially up to 950 if readable | Preserve relevant depth and comfortable spacing; avoid padding |

Years and word counts are recommendation signals, not eligibility restrictions. A user can select either target. If verified relevant content cannot meet the requested fill band, report that honestly and retain the safe draft.

### ATS mechanics and vendor-specific cautions

The supplied vendor architecture research describes a typical flow: optional OCR → text extraction → tokenization → section segmentation → named-entity recognition → structured output. Extraction loss can propagate into downstream fields, but specific implementations differ. Use these descriptions to design test fixtures, not to promise vendor compatibility.

| Platform | Reported role/behavior | Layout risk described in supplied research | Practical export guidance |
|---|---|---|---|
| Workday | Vendor estimate: around 39% of Fortune 500; autofills application fields searched by recruiters | Horizontal column interleaving; merged unrelated jobs/dates | Single-column selectable PDF or clean DOCX; consistent dates; inspect populated fields |
| Greenhouse | Tech/startups; scorecards and Boolean search; a March 2026 parse-failure list is cited | Columns, tables, image resumes, header/footer contact details, incomplete titles; reported 2.5 MB limit | Keep files small and body text linear; resume parsing is distinct from screening-answer auto-rejection |
| Lever | Tech/mid-market; opportunity-based candidate view | A vendor-blog test reportedly lost a right sidebar and yielded an empty skills array | Inspect raw extraction and autofill; single-column export is the lower-risk default; no public comprehensive failure list established here |
| iCIMS | Healthcare, retail, staffing, mid-market; validation and candidate-ranking features | Columns/tables can scramble; header/footer text may disappear | Upload a linear resume, then verify populated fields before completing manual entry |
| Oracle Taleo | Legacy government/healthcare use; the research reports closure to new customers in February 2026 | Columns, text boxes, headers/footers, custom headings, mixed dates, decorative bullets | Conservative single-column body content; verify current product details before reuse |

Vendor percentages in the supplied material are inconsistent and unaudited. One source gives both about 22% and 34% for multi-column problems, alongside 17–22% header/footer losses, 15–17% unusual-label problems, and about 12% each for date and decorative-bullet issues. Another claims 96% single-column versus 78% two-column completeness and under 2% errors for Calibri/Arial versus over 20% for custom fonts. Do not turn these figures into score penalties or acceptance guarantees.

File-format guidance is also conditional. One parser guide favors DOCX XML order, while other guides describe both clean selectable PDFs and DOCX as reliable. Follow the employer's requested format and ship both. DOCX structure still needs auditing; XML order alone does not guarantee every parser's interpretation.

### Rendering-engine trade-offs

| Engine | Reference | Templates and preview | Fit measurement | Native DOCX | Recommended role |
|---|---|---|---|---|---|
| Python DOCX + LibreOffice | Current Customize-Resume | Preserves master styling; maintaining many visual layouts is harder | Requires PDF conversion, already available | Yes | Retain Master Fidelity and existing golden path |
| HTML/CSS Paged Media + Playwright | Resume-Matcher pattern | Strong CSS themes and browser/PDF parity | DOM measurement plus actual printed-PDF validation | No; parallel builder needed | Candidate visual PDF engine if Chromium overhead is acceptable |
| WeasyPrint | Python HTML/CSS compilers | Good paged-media support; browser preview can differ | Compile-time layout plus exported-PDF measurement | No; parallel builder needed | Candidate Python-oriented renderer; validate native dependencies and CSS differences |
| Typst | RenderCV | Strong typography; less direct web customization | Deterministic layout and breaks | No | Defer to a future academic/LaTeX-oriented export option |

Choose one visual PDF engine after a small fixture comparison. Do not add Playwright and WeasyPrint as simultaneous production renderers without a demonstrated requirement. Keep font files, renderer versions, locale, and page geometry controlled for reproducible results.

### Canonical content and style-token contract

Adopt strict separation between pure Resume JSON content and a design-token object, validated through Pydantic and exported JSON Schema. Preserve existing master models through an explicit migration/adapter rather than replacing working imports without compatibility.

The content schema should include stable section/role/bullet IDs, facts, source references, and proven-skill references. Display choices belong to the snapshot/design layer. A template swap must not silently modify content, dates, claims, or evidence.

Proposed design contract:

| Token | Values or meaning |
|---|---|
| `template_id` | One registered template identifier |
| `page_size` | `us-letter` or `a4` |
| `page_target` | `1`, `2`, or `auto` |
| `margins` | Explicit unit-bearing top/right/bottom/left values |
| `font_family`, `font_size` | Available font family and body size, with template-specific limits |
| `line_height` | Unitless multiplier within tested bounds |
| `section_gap`, `bullet_gap` | Explicit spacing tokens |
| `accent_color` | Validated color with legible contrast |
| `section_order`, `section_visibility` | Ordered stable IDs and per-snapshot visibility |
| `locale` | Optional `en`, `de`, `fr`, or `ar`; localization requires directionality testing |
| `content_lock` | Enabled by default for automatic line tightening |

Store schema and rubric versions with snapshots. Keep any user-selected `auto` mode distinct from its resolved target so the UI can explain the recommendation.

### Synchronized PDF and DOCX exports

Both outputs must consume the same validated content order, visibility, date strings, and design contract:

- **PDF:** Render HTML/CSS Paged Media through the selected engine. Use `@page` and, when needed, `@page :first`; US Letter is `8.5in 11in`, A4 is `210mm 297mm`. Apply `break-after: avoid` to headings, appropriate `break-inside: avoid` to job headers/bullets, and `orphans: 2; widows: 2`. Avoid forcing an entire long role onto one page. Use automatic content height and no forced final page break to prevent trailing blank pages.
- **DOCX:** Use a parallel linear `python-docx` builder consuming the same ordered snapshot. Keep the existing uploaded-master pipeline for Template 1. Mirror headings, dates, text, and basic style tokens, and audit XML order separately.
- **Pagination:** Explain that Word viewers may move lines relative to the PDF preview; the supplied estimate of one or two lines is not a guaranteed bound. Check LibreOffice output with `pdftoppm` and measure actual page count for the supported environment.
- **Re-importable PDF:** Optionally attach a versioned `resume.json`, following the supplied Hammidu/FlateDecode pattern. Embed only the selected export snapshot and its approved source representation; make attachment behavior visible and optional. Audit extraction with and without the attachment and test round-trip recovery.

Use PDF extraction and DOCX readback to compare content, not only visual similarity. A safe-linear DOCX or ATS-Safe Mirror may intentionally differ visually from a two-column PDF while preserving approved facts and order.

### Six-template launch catalog

Ship Templates 1–4 first; introduce Templates 5–6 after parse-risk UI and mirror exports exist.

| # | Template | Layout/reference | Proposed badge and limits | Audience | Exports |
|---|---|---|---|---|---|
| 1 | Master Fidelity | Preserve uploaded DOCX styles and normalized tabs | Audited: inherited layout must be checked; no automatic compatibility assumption | Existing users who want their own formatting | DOCX + PDF |
| 2 | Classic Harvard | Single-column serif, conservative rules; Harvard/Classic references | ATS-Safe default: passes local single-column audit; no universal vendor guarantee | Finance, consulting, legal, academia, executives | PDF + DOCX |
| 3 | Standard Engineering | Single-column sans-serif; crisp right-aligned dates | ATS-Safe default: same audit boundary | Software, data, ML, product, enterprise applications | PDF + DOCX |
| 4 | Compact High-Density | Single-column with tighter vertical rhythm | ATS-Safe default above tested floors; warn below 10 pt | Seven-to-fifteen-year careers needing dense one-page or full two-page output | PDF + DOCX |
| 5 | Structured Left-Label | Labels in a left column, inspired by Structured | Caution: inspect extraction; particular concern for Workday/Taleo | Modern technical applications and direct review | PDF + safe-linear DOCX |
| 6 | Split / Modern Deedy | Two-column sidebar | Human-First warning: column interleaving or sidebar loss possible; show local audit findings and vendor cautions | Referrals, direct email, design/sales, human review | PDF + one-click ATS-Safe Mirror |

“ATS-Safe” is a tested local layout designation, not certification by Workday, Greenhouse, Lever, iCIMS, or Taleo. Avoid a blanket “safe for all Big Five” promise.

Bake conservative defaults into Templates 2–4 and the mirror:

- Contact information in page-one body text, never exclusively in Word headers or footers.
- Standard labels: Summary, Work Experience, Education, Skills, Certifications, with audited localized equivalents when enabled.
- One date style per document: `Mon YYYY` or `MM/YYYY`.
- Standard bullets; no icons, skill bars, or decorative text substitutes.
- Selectable text with tested glyph/font coverage and files comfortably under the configured size threshold.
- Body text generally 10–12 pt and headings 14–16 pt; validate actual readability rather than treating a size alone as proof.

### Five-stage dynamic auto-fit algorithm

Never silently shrink fonts or delete evidence. Show chosen density settings and fit decisions. The numeric bounds below are proposed starting defaults, including a 0.70-inch initial margin and 10-point normal floor.

#### Stage 0 — Measure true rendered height

Render at the selected US Letter or A4 geometry and calculate occupancy from the real output:

$$
F = \frac{\text{rendered content height}}{\text{usable page height}}.
$$

For paginated output, extend the existing `PageFill.units` convention: `F = page_count - 1 + last_page_fill`, with first-page/header differences handled explicitly. Track actual page count separately; `F` is occupancy, not a substitute for overflow, blank-page, or fragmentation checks. DOM height can accelerate previews but the final PDF remains the authoritative measurement.

Proposed bands:

| Target/condition | Occupancy `F` | Interpretation |
|---|---|---|
| One-page target | `[0.88, 1.00]` and exactly one page | Comfortable fill without overflow |
| Two-page target | `[1.70, 2.00]` and exactly two pages | Purposeful second page |
| Slight second-page spill | `(1.00, 1.35]` | Try safe spacing or line tightening |
| Sparse second page | `(1.35, 1.55]` | Consider one page or restore relevant evidence |
| Other underfill | Below the selected target band | Review available evidence; never add filler solely to hit a number |

These bands borrow the supplied 30% trailing-gap idea but remain configurable heuristics. A short verified resume can be valid even if it cannot fill 88% of a page.

#### Stage 1 — Safe spacing and density adjustments

Apply a deterministic sequence of visible token changes, re-rendering after each step and stopping as soon as the target is met:

| Knob | Starting value | Proposed normal floor |
|---|---|---|
| Section gap | 14 px | 8 px |
| Bullet spacing | 4 px | 1.5 px |
| Line height | 1.30 | 1.12 |
| Margins | 0.70 in | 0.50 in |
| Body font | Template default | 10 pt |

Offer 9.5 pt only as an explicit Ultra-Compact option with a readability warning. Never cross normal floors silently. Text is unchanged in this stage, but visual readability still needs checking.

Master Fidelity currently promises unchanged fonts and margins. Keep that promise as its default; density adjustments require a clearly selected formatting mode rather than silently changing the uploaded layout.

#### Stage 2 — Content-locked line-wrap tightening

Use existing font-metric linefit to find widow wraps, especially bullets extending a line by only one to three words. With Content Lock enabled, optional LLM rewriting can remove filler or improve syntax while preserving every supported metric, tool, scope, qualifier, and claim.

Every candidate must:

1. Trace back to the original bullet and approved evidence.
2. Pass existing Never-Invents fact and outcome checks.
3. Retain required claim/evidence elements, not merely avoid new ones.
4. Improve measured layout without damaging grammar or meaning.
5. Fall back to the previous valid text if validation fails.

Reducing three bullets that barely occupy three lines to two lines each recovers three lines. This is a wrap discontinuity, not a proportional text-height approximation. Do not claim “zero evidence loss” solely because a lexical validator passed; preserve provenance and show reviewable diffs.

#### Stage 3 — Relevance-ranked pruning or expansion

If the draft still misses the target, rank optional bullets/projects by supported JD relevance using keyword overlap or optional embeddings, following the supplied `evidence.py` pattern.

- Present a tick-box checklist of proposed hides. Nothing is removed until the user approves the selection.
- Store visibility changes in the application snapshot, leaving the Master Resume intact.
- To fill page two, offer hidden, verified, high-relevance master bullets or projects for restoration.
- When there is no JD, use an explained general-relevance ordering rather than silently importing a previous job's priorities.
- Keep protected role budgets and mandatory content explicit; approved pruning must not bypass factual validation.
- If no safe result fits, explain the conflict and offer the valid alternatives. Never fabricate content, secretly delete it, or shrink below the selected floors to force success.

#### Stage 4 — Fragmentation guard and ATS round-trip audit

Check final output for:

- Stranded headings or role titles.
- Blank pages, clipped lines, and unintended overflows.
- Broken bullet or header grouping.
- PDF extraction order and retained contact details.
- DOCX XML order and content parity.
- Embedded fonts and glyph availability.
- Provenance and approved snapshot visibility.

Display a live status such as:

```text
Page Fill: 94% of 1 Page · Content Lock: ON · Floor: 10 pt
Quality: 86/100 · JD Match: 78/100 · ATS Parse Audit: Warn
```

Enable final download for a validated artifact under the existing export policy. If a requested fit remains unresolved, show that result explicitly; cosmetic underfill is different from a factual validation failure or a corrupted export. Avoid relabeling an unresolved target as a successful auto-fit.

## 6. Phased implementation roadmap and guardrails

Build incrementally on Python 3.12+, `uv`, SQLite, LibreOffice, and OpenRouter. Preserve golden rendering regressions and the existing anti-fabrication boundary throughout.

The paths below are proposed responsibilities, not an instruction to replace the package layout. Integrate under `tailor/` and reuse `tailor/models.py`, `tailor/pipeline/score.py`, `tailor/render/measure.py`, `tailor/render/fit.py`, `tailor/render/linefit.py`, and existing validators where appropriate.

### Delivery plan

| Phase | Deliverables | Proposed modules/responsibilities | Acceptance gate |
|---|---|---|---|
| 1: Schema and scorer core | Versioned content/design schemas; JD-agnostic quality score with 35/25/20/20 profile; raw PDF/DOCX parse audit | `tailor/schema/resume.py`, `tailor/scoring/quality.py`, `tailor/scoring/ats_parse.py`, proposed `config/rubric.yaml` | Sub-second deterministic rescoring on declared fixtures/hardware, zero LLM calls; raw text beside preview; weak verbs, missing metrics, mixed dates, and header-only contacts diagnosed |
| 2: Templates and fit engine | First four templates; Letter/A4; 1-page/2-page/Auto; Stages 0–1; synchronized linear DOCX builder | Template registry and CSS; one selected visual renderer; existing render measurements/fit integration; `tailor/export/docx_builder.py` | All designated fit-capable golden fixtures hit target page count deterministically; impossible cases report unresolved fit; zero stranded headings; clean DOCX XML readback; Master Fidelity golden preserved |
| 3: Interactive UX and Content Lock | Line-level diagnostic drawer; click/edit/rescore; Stage 2 condensing; Stage 3 approved hides/restores; section order and visibility controls | Split-pane UI, immutable SQLite snapshots, `tailor/tailoring/condense.py` integrated with validators | Adversarial fixtures add zero unsupported numbers/skills; required meaning retained in condensing fixtures; per-job hides do not mutate master; live fill meter responds promptly |
| 4: Advanced modes and trust polish | Structured/Split templates; risk badges and safe mirror; optional embeddings; expanded dynamic match profile and 79 cap; optional embedded JSON; localization | `tailor/scoring/match.py` or extension of existing scorer; `tailor/export/pdf_embed.py`; `pytest` and `tools.browser_review` | PDF attachment round trip; known two-column fixtures trigger appropriate extraction warnings; JD changes alone never alter Quality Score; localized exports pass glyph/order checks |

The four delivery phases are separate from fit Stages 0–4. Phase 2 covers lossless formatting; Phase 3 introduces optional content edits with review.

### Phase 1 checklist: schema and deterministic diagnostics

- [ ] Define versioned Resume JSON, evidence references, and style-token schema.
- [ ] Add adapters for current master import, proven skills, and saved snapshots.
- [ ] Give every diagnostic a stable content ID and rule ID.
- [ ] Implement the proposed Quality Score profile and inspectable point breakdown.
- [ ] Keep optional semantic feedback outside deterministic base-score arithmetic.
- [ ] Extract and display PDF text; audit DOCX XML independently.
- [ ] Record rubric, extractor, and schema versions with diagnostic results.
- [ ] Demonstrate that adding a JD leaves Layer A unchanged for the same snapshot.

### Phase 2 checklist: templates, export parity, and safe fit

- [ ] Compare visual PDF renderers on representative synthetic fixtures and select one.
- [ ] Add Master Fidelity, Classic Harvard, Standard Engineering, and Compact High-Density.
- [ ] Add Letter/A4 and explicit 1-page/2-page/Auto choices.
- [ ] Extend actual PDF measurement for per-template geometry and occupancy bands.
- [ ] Implement deterministic Stage 1 spacing steps and visible legibility floors.
- [ ] Keep Master Fidelity's unchanged-layout behavior as its default.
- [ ] Generate linear DOCX from the same approved snapshot/order as PDF.
- [ ] Validate extraction, text parity, page count, and fragmentation across exports.
- [ ] Report impossible fits without silent evidence loss or forced success.

### Phase 3 checklist: editing and approved content changes

- [ ] Add line-level issue navigation and deterministic immediate rescoring.
- [ ] Add Content Lock with provenance-preserving diffs and safe fallback.
- [ ] Run every condensation through existing validators plus retained-evidence checks.
- [ ] Require tick-box approval for snapshot hides and restorations.
- [ ] Persist section order, visibility, and design tokens per application snapshot.
- [ ] Verify undo/redo and snapshot restoration include formatting and visibility.
- [ ] Verify the master is unchanged by all per-job fit operations.

### Phase 4 checklist: advanced templates and portability

- [ ] Add Structured and Split/Modern Deedy only with risk labels and tested audits.
- [ ] Add a one-click single-column ATS-Safe Mirror.
- [ ] Introduce the expanded match profile behind an explicit version/config choice.
- [ ] Test missing-category reweighting, empty JD handling, required-skill caps, and hard flags.
- [ ] Keep optional embeddings reproducible and separate from proof of skill.
- [ ] Add optional versioned PDF source attachment and round-trip recovery.
- [ ] Add localized headings and test RTL behavior for Arabic.
- [ ] Keep PDF, DOCX, and open JSON available through local exports.

### Engineering anti-patterns

| Anti-pattern | Reported market precedent or risk | Enforcement rule |
|---|---|---|
| Relaxing provenance during condensing | Jobright test reportedly inserted Go absent from source | Run Never-Invents checks on every Stage 2 rewrite; block unsupported skills/numbers in applied fixes; verify preserved claims |
| Conflating quality with JD match | Rezi reportedly changed 71 → 74 after a JD was added | Distinct Quality, JD Match, and Parse Audit cards; JD input alone cannot alter Layer A |
| Silent deletion or master mutation | Auto-fit can remove useful proof | Snapshot-only hides/order/tokens; explicit tick-box approval; master stays intact |
| Shipping two columns without risk disclosure | Reported sidebar loss and interleaving | Human-First badge, raw extraction inspection, one-click linear mirror |
| Claiming a universal ATS passing score | Proprietary parsers and employer configurations vary | Show extracted text, exact missing requirements, and local findings; no universal ATS number |
| Restricting access to user data | Resume.io's reported free TXT-only export | Local PDF, DOCX, JSON remain available; optional PDF source attachment |
| Treating heuristic limits as facts | Proposed word counts, page bands, and font floors need calibration | Version defaults, explain deductions, test on varied synthetic resumes, and allow justified profile differences |

### Validation and completion criteria

Use existing synthetic fixtures and add targeted cases where the new behavior requires them:

- **Factual safety:** Attempt invented tools, new numbers, altered dates, unsupported outcomes, removed qualifiers, and deleted scope during tightening. Reject or retain the last valid version.
- **Score separation:** Identical content/layout produces identical Quality Score across unrelated JDs; a JD change can affect only job-dependent diagnostics.
- **Scoring math:** Active weights sum to one; absent categories drop out; empty JDs produce an insufficient-information state; caps and hard flags show exact reasons.
- **Layout:** Cover Letter/A4, one/two pages, long names, long URLs, multilingual glyphs, widow wraps, blank trailing pages, and infeasible content budgets.
- **Exports:** Compare approved content across JSON, PDF extraction, and DOCX XML; check font embedding, actual page count, and fragmentation. Pixel review supplements structural checks.
- **Snapshots:** Verify hides, restores, order, tokens, undo/redo, and template changes never alter the master or silently change facts.
- **Portability:** Round-trip an attached source snapshot when enabled; exports without attachments remain fully usable.
- **Performance:** Measure declared sub-second rescore targets on representative fixtures and hardware. Run renderer/inference work separately from instant deterministic scoring.

For implementation work, run the repository's required checks, including `uv run pytest`, `uv run ruff check`, relevant golden render tests, and `uv run python -m tools.browser_review` for UI changes. Use dependency-aware tests when LibreOffice, Poppler, or the visual renderer is unavailable; report skipped coverage explicitly.

The next phase is complete when users can select a page target and template, retain verified evidence through every edit, download synchronized local formats, and inspect three distinct diagnostics with reproducible reasons for each result.

