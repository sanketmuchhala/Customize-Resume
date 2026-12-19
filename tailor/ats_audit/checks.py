"""Shared deterministic text checks, independent of extraction libraries."""

from __future__ import annotations

import re
import unicodedata

from .models import AuditFinding, Extraction

EMAIL = re.compile(r"[A-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Z0-9](?:[A-Z0-9.-]*[A-Z0-9])?\.[A-Z]{2,}", re.I)
PHONE = re.compile(r"(?<!\w)(?:\+?\d[\d ().-]{7,}\d)(?!\w)")
STANDARD_BULLETS = {"•", "-", "–", "*", "·"}


def contacts(text: str) -> set[str]:
    found = {"email"} if EMAIL.search(text) else set()
    for match in PHONE.finditer(text):
        digits = re.sub(r"\D", "", match.group())
        # Do not confuse a year/month range with a phone number.
        date_range = re.fullmatch(r"\d{4}[-/]\d{1,2}\s*[-–]\s*\d{4}[-/]\d{1,2}", match.group())
        if 10 <= len(digits) <= 15 and not date_range:
            found.add("phone")
    return found


def heading_key(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).strip(" \t:—–-\n").split()).casefold()


def section_names(config: dict) -> set[str]:
    return {heading_key(name) for canonical, aliases in config["standard_section_headings"].items()
            for name in [canonical, *aliases]}


def shared_checks(extracted: Extraction, config: dict, *, is_pdf: bool) -> list[AuditFinding]:
    findings = []
    if not extracted.raw_text.strip():
        findings.append(AuditFinding(
            "selectable_text", "fail", "No extractable text",
            "No non-whitespace text was extracted. The file may be image-only, scanned, or empty.",
            "Export selectable text from the source document, or apply and verify OCR before submitting.",
        ))

    body = "\n".join(line.text for line in extracted.lines if line.page == 1 and line.region == "body")
    other_regions = "\n".join(line.text for line in extracted.lines if line.region != "body")
    missing = {"email", "phone"} - contacts(body)
    if missing:
        trapped = missing & contacts(other_regions)
        detail = f"Page 1 main body is missing: {', '.join(sorted(missing))}."
        if trapped:
            detail += f" Found outside the main body: {', '.join(sorted(trapped))}."
        findings.append(AuditFinding(
            "contact_in_body", "fail", "Contact details missing from page-one body", detail,
            "Place a selectable email address and phone number in ordinary page-one body paragraphs, "
            "outside headers, footers, textboxes, and layout tables.",
        ))
    elif contacts(other_regions):
        findings.append(AuditFinding(
            "contact_in_body", "warn", "Contact details also occur in peripheral regions",
            "Email or phone text appears in a header/footer or layout container; body copies were found.",
            "Keep the ordinary page-one body copies and verify the application's populated contact fields.",
        ))

    standard = section_names(config)
    creative = {heading_key(name) for name in config.get("nonstandard_heading_examples", [])}
    main_lines = [line for line in extracted.lines if line.region in {"body", "table", "textbox"} and line.text.strip()]
    first_heading = next((i for i, line in enumerate(main_lines)
                          if heading_key(line.text) in standard | creative), len(main_lines))
    unusual = set()
    for index, line in enumerate(main_lines):
        key = heading_key(line.text)
        styled_short = (index > first_heading and line.heading_candidate and len(line.text.split()) <= 6
                        and not re.search(r"\d|@|https?://", line.text))
        if key in creative or (styled_short and key not in standard):
            unusual.add(line.text.strip())
    if unusual or (main_lines and not any(heading_key(line.text) in standard for line in main_lines)):
        examples = "; ".join(sorted(unusual)) or "No recognized section headings were extracted."
        findings.append(AuditFinding(
            "standard_section_headings", "warn", "Review section heading names", examples,
            "Use familiar labels such as Summary, Work Experience, Education, Skills, Certifications, or Projects.",
        ))

    styles = date_styles(extracted.raw_text, config["accepted_date_formats"])
    if len(styles) > 1:
        examples = "; ".join(f"{style}: {matches[0]}" for style, matches in sorted(styles.items()))
        findings.append(AuditFinding(
            "date_format_consistency", "warn", "Mixed date formats", examples,
            "Use a single accepted date style throughout, for example Jan 2024 or 05/2024.",
        ))

    bad_glyphs = sorted({char for char in extracted.raw_text
                         if unicodedata.category(char) == "Co" or _emoji(char) or char == "\ufffd"})
    empty_bullets = sum(line.empty_bullet or line.text.strip() in STANDARD_BULLETS for line in extracted.lines)
    unresolved_glyphs = bool(re.search(r"\(cid:\d+\)", extracted.raw_text))
    if bad_glyphs or empty_bullets or unresolved_glyphs:
        detail = f"Empty bullets: {empty_bullets}."
        if bad_glyphs:
            codes = ", ".join(f"U+{ord(c):04X}" for c in bad_glyphs)
            detail += f" Decorative/private-use/unreadable glyphs: {codes}."
        if unresolved_glyphs:
            detail += " Unresolved PDF character IDs were extracted."
        findings.append(AuditFinding(
            "bullet_hygiene", "warn", "Review bullets and extracted glyphs", detail,
            "Remove empty list items and replace decorative or font-specific symbols with a standard bullet or hyphen.",
        ))

    by_page: dict[int, list] = {}
    for line in main_lines:
        by_page.setdefault(line.page, []).append(line)
    for page, lines in sorted(by_page.items()):
        # A final recognized heading has no following body content on this page.
        last = lines[-1]
        if heading_key(last.text) in standard | creative:
            findings.append(AuditFinding(
                "stranded_headings", "warn", "Section heading has no following page content",
                f"Page {page} ends with '{last.text.strip()}'."
                + (" DOCX pagination uses explicit page boundaries only." if not is_pdf else ""),
                "Keep the heading with its first content paragraph and verify the rendered PDF.",
            ))
    return findings


def date_styles(text: str, patterns: dict[str, str]) -> dict[str, list[str]]:
    """Resolve overlapping date patterns longest-first, independent of YAML order."""
    candidates = [(match.start(), match.end(), style, match.group())
                  for style, pattern in patterns.items() for match in re.finditer(pattern, text, re.I)]
    occupied: list[tuple[int, int]] = []
    result: dict[str, list[str]] = {}
    for start, end, style, value in sorted(candidates, key=lambda item: (-(item[1] - item[0]), item[0], item[2])):
        if any(start < old_end and end > old_start for old_start, old_end in occupied):
            continue
        occupied.append((start, end))
        result.setdefault(style, []).append(value)
    return result


def _emoji(char: str) -> bool:
    code = ord(char)
    return 0x1F000 <= code <= 0x1FAFF or 0x2600 <= code <= 0x27BF
