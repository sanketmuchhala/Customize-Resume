# Content quality review

Date: 2026-12-13
Method: `uv run python tools/quality_review.py`
Data: Sanitized synthetic Alex Rivera resume, no personal customer data
Model: OpenRouter model configured in `config/settings.toml`

Every sample used the complete extraction, Skills database, relevance, rewrite, DOCX, PDF, one-page, one-line, fact, and writing validation pipeline. Every final page was rasterized and inspected. Real-resume renders remain under ignored `data/` paths and require licensed Calibri before they can be reviewed.

## First-pass findings and corrections

The first run exposed two issues:

1. A Unicode nonbreaking hyphen caused a valid GRC bullet to be reported as unmapped. PDF matching now applies Unicode NFKC normalization and folds hyphen variants before comparing text.
2. The IT rewrite opened with "Automated Python scripts", which is an awkward verb-object relationship. That phrase was added to the writing rules and the affected samples were regenerated.

The second run passed every audit for GRC and IT. SOC already passed. Final images below come from the passing outputs.

## SOC Analyst

![SOC Analyst final page](images/quality-soc_analyst-1.png)

Match score: 36.5. The score reflects missing or unproven requirements and is not a statement about visual quality.

Recruiter scan:

- Splunk, SIEM, Nessus, Python, and the 150+ alert metric are visible immediately.
- Windows, Active Directory, Wazuh, and MITRE ATT&CK add useful adjacent evidence.
- Verbs are specific and varied. Technical terms lead the bullets without fabricated outcomes.
- The security evidence is relevant, but the document does not prove every requested framework or tool. The score and Gaps panel must remain visible to the user.
- The lower-page whitespace is the result of limited source content. It is not filled with generic claims or altered spacing.

## GRC Analyst

![GRC Analyst final page](images/quality-grc_analyst-1.png)

Match score: 40.5.

Recruiter scan:

- Nessus remediation tracking, SIEM triage, Python reporting, and packet-filtering work are easy to find.
- This is useful security operations evidence, but it does not show the same depth in governance, audits, enterprise risk, or control ownership. The resume does not invent those experiences.
- The final wording is natural and direct. "Developed", "Analyzed", "Executed", "Configured", "Managed", "Constructed", "Simulated", and "Performed" avoid repeated openings within each role.
- The source numbers remain visible and bold emphasis stays limited to relevant database skills.

## IT Systems Administrator

![IT Systems Administrator final page](images/quality-it_systems_administrator-1.png)

Match score: 66.7.

Recruiter scan:

- Windows endpoint configuration, Active Directory, Python automation, firewall logs, and networking-related work form a credible systems administration narrative.
- The 40-workstation metric and specific account-management tasks provide useful evidence quickly.
- AWS, Entra ID, and other unproven requirements remain gaps rather than unsupported skills on the page.
- The corrected opening now uses "Developed Python scripts" rather than the awkward "Automated Python scripts". The other bullets use precise action verbs and retain source facts.

## Final verdict

All three samples are readable in a 30-second scan, use one rendered page, keep every bullet to one rendered line, and preserve the no-invention guarantee. The weakest area is role-specific evidence coverage, not presentation. The application correctly exposes that weakness through scores and Gaps instead of hiding it with fabricated content.

Validation at the time of this review: `164 passed, 1 skipped`. The skip is the opt-in real-resume golden test that requires licensed Calibri.
