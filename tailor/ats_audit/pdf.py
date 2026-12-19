"""PDF content-stream text plus independent spatial/text-flow word passes."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from statistics import median

from .models import AuditFinding, Extraction, TextLine


def _font_name(value) -> str:
    if isinstance(value, bytes):
        value = value.decode("latin-1", errors="replace")
    value = str(getattr(value, "name", value)).lstrip("/")
    return re.sub(r"^[A-Z]{6}\+", "", value)


def _stream_text(chars: list) -> str:
    """Preserve encounter order; infer separators without grouping text boxes."""
    result = []
    previous = None
    for char in chars:
        text = char.get_text()
        if previous is not None:
            if abs(char.y0 - previous.y0) > max(2.0, char.size * 0.35):
                result.append("\n")
            elif char.x0 < previous.x0 - 2:
                result.append("\n")
            elif char.x0 - previous.x1 > max(1.5, char.size * 0.2):
                result.append(" ")
        result.append(text)
        previous = char
    return "".join(result).strip()


def _font_resources(resources, used: set[str], resolve, seen: set[int] | None = None) -> set[str]:
    seen = set() if seen is None else seen
    resources = resolve(resources) or {}
    if id(resources) in seen:
        return set()
    seen.add(id(resources))
    unembedded = set()
    for font_ref in (resolve(resources.get("Font", {})) or {}).values():
        font = resolve(font_ref)
        base_name = _font_name(font.get("BaseFont", ""))
        if base_name not in used:
            continue  # Ignore unused Helvetica resources inserted by some writers.
        descendants = resolve(font.get("DescendantFonts", [])) or []
        fonts = [resolve(child) for child in descendants] or [font]
        for child in fonts:
            if _font_name(child.get("Subtype", "")) == "Type3":
                continue  # Type3 glyph programs are contained in the PDF itself.
            descriptor = resolve(child.get("FontDescriptor", {})) or {}
            if not any(descriptor.get(key) for key in ("FontFile", "FontFile2", "FontFile3")):
                unembedded.add(base_name)
    for reference in (resolve(resources.get("XObject", {})) or {}).values():
        obj = resolve(reference)
        attrs = getattr(obj, "attrs", {})
        if attrs.get("Resources"):
            unembedded.update(_font_resources(attrs["Resources"], used, resolve, seen))
    return unembedded


def _word_rows(words: list[dict]) -> list[list[dict]]:
    rows: list[list[dict]] = []
    for word in sorted(words, key=lambda word: (word["top"], word["x0"])):
        if rows and abs(word["top"] - rows[-1][0]["top"]) <= 3:
            rows[-1].append(word)
        else:
            rows.append([word])
    return [sorted(row, key=lambda word: word["x0"]) for row in rows]


def _words_text(words: list[dict]) -> str:
    lines = []
    previous_top = None
    for word in words:
        if previous_top is None or abs(word["top"] - previous_top) > 3:
            lines.append(word["text"])
        else:
            lines[-1] += " " + word["text"]
        previous_top = word["top"]
    return "\n".join(lines)


def _only_date(words: list[dict], config: dict) -> bool:
    text = " ".join(word["text"] for word in words)
    for pattern in config["accepted_date_formats"].values():
        text = re.sub(pattern, "", text, flags=re.I)
    text = re.sub(r"\b(?:present|current|to)\b", "", text, flags=re.I)
    return not text.strip(" \t-–—/|(),.")


def _column_check(spatial: list[dict], flow: list[dict], raw: str, width: float,
                  page: int, config: dict, stats: list | None = None) -> AuditFinding | None:
    rows = _word_rows(spatial)
    gaps = []
    for row in rows:
        for index, (left, right) in enumerate(zip(row, row[1:])):
            if right["x0"] - left["x1"] < config["column_min_gutter_pt"]:
                continue
            left_words, right_words = row[:index + 1], row[index + 1:]
            # Right-aligned dates and isolated bullets are not evidence of a sidebar.
            if (len(left_words) < 2 or len(right_words) < 2 or _only_date(right_words, config)
                    or _only_date(left_words, config)):
                continue
            if left["x1"] < width * 0.85 and right["x0"] > width * 0.15:
                gaps.append((left["x1"], right["x0"], row[0]["top"]))
    minimum = config["column_min_parallel_rows"]
    best = []
    for left, right, _ in gaps:
        split = (left + right) / 2
        overlap = [gap for gap in gaps if gap[0] <= split <= gap[1]]
        if len({round(gap[2], 1) for gap in overlap}) > len({round(gap[2], 1) for gap in best}):
            best = overlap

    # Staggered sidebar baselines need not line up with main-column rows.
    # Look for repeated, vertically overlapping line bands separated by a gutter.
    if len(best) < minimum:
        eligible_rows = [row for row in rows if len(row) >= 2 and not _only_date(row, config)]
        starts = sorted({row[0]["x0"] for row in eligible_rows})
        for left_start, right_start in zip(starts, starts[1:]):
            if right_start - left_start < config["column_min_gutter_pt"]:
                continue
            split = (left_start + right_start) / 2
            left_rows = [row for row in eligible_rows if row[-1]["x1"] < split]
            right_rows = [row for row in eligible_rows if row[0]["x0"] > split]
            if min(len(left_rows), len(right_rows)) < minimum:
                continue
            overlap_top = max(min(row[0]["top"] for row in left_rows),
                              min(row[0]["top"] for row in right_rows))
            overlap_bottom = min(max(row[0]["top"] for row in left_rows),
                                 max(row[0]["top"] for row in right_rows))
            if overlap_bottom - overlap_top >= 20:
                left_edge = max(row[-1]["x1"] for row in left_rows)
                right_edge = min(row[0]["x0"] for row in right_rows)
                best = [(left_edge, right_edge, row[0]["top"]) for row in left_rows]
                break

    # Distinct passes can lose text even without enough rows to prove a gutter.
    def normalize(text):
        return Counter(re.findall(r"\w+", text.casefold()))
    spatial_tokens = normalize(" ".join(word["text"] for word in spatial))
    flow_tokens = normalize(" ".join(word["text"] for word in flow))
    raw_tokens = normalize(raw)
    missing_flow = sum((spatial_tokens - flow_tokens).values())
    missing_raw = sum((spatial_tokens - raw_tokens).values())
    parallel_rows = len({round(gap[2], 1) for gap in best})
    if parallel_rows < minimum and max(missing_flow, missing_raw) < 3:
        return None

    split = median([(left + right) / 2 for left, right, _ in best]) if best else width / 2
    # A flow-order right-to-left jump at the next baseline is row-wise column
    # interleaving. A large top reset can instead be a column-major sidebar.
    row_jumps = sum(left["x0"] > split > right["x0"]
                    and 0 < right["top"] - left["top"] < 40
                    for left, right in zip(flow, flow[1:]))
    column_resets = sum(right["top"] < left["top"] - 30
                        and abs(right["x0"] - left["x0"]) > config["column_min_gutter_pt"]
                        for left, right in zip(flow, flow[1:]))
    spatial_order = [(word["text"], round(word["x0"], 1), round(word["top"], 1)) for word in spatial]
    flow_order = [(word["text"], round(word["x0"], 1), round(word["top"], 1)) for word in flow]
    if stats is not None:
        # The same evidence as the finding's prose, structured for callers (Layer A's cap).
        stats.append({"page": page, "parallel_rows": parallel_rows, "row_jumps": row_jumps,
                      "column_resets": column_resets, "order_differs": spatial_order != flow_order,
                      "missing_from_flow": missing_flow, "missing_from_stream": missing_raw})
    return AuditFinding(
        "column_order_integrity", "warn", "Column/sidebar reading order needs review",
        f"Page {page}: {parallel_rows} text rows support a column gutter; "
        f"flow-order right-to-left row jumps: {row_jumps}; column resets: {column_resets}; "
        f"spatial and flow order differ: {spatial_order != flow_order}; "
        f"spatial tokens absent from flow/stream passes: {missing_flow}/{missing_raw}. "
        "Geometry suggests separate text regions; it does not prove a particular ATS will lose text.",
        "Compare all extracted text passes, especially sidebar skills and dates, or export a single-column mirror.",
    )


def extract_pdf(path: Path, config: dict) -> Extraction:
    import pdfplumber
    from pdfminer.converter import PDFPageAggregator
    from pdfminer.layout import LTChar, LTContainer
    from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
    from pdfminer.pdfpage import PDFPage
    from pdfminer.pdftypes import resolve1

    result = Extraction(metadata={
        "format": "pdf",
        "reading_order": "pdfminer character encounter order, laparams=None; separators inferred from positions.",
        "contact_region_basis": (
            f"Geometric top/bottom {config['header_footer_region_pt']} pt bands, not semantic tags."
        ),
    })
    raw_pages = []
    fonts_by_page = []

    def flatten(item):
        if isinstance(item, LTChar):
            yield item
        elif isinstance(item, LTContainer):
            for child in item:
                yield from flatten(child)

    with path.open("rb") as source:
        manager = PDFResourceManager()
        device = PDFPageAggregator(manager, laparams=None)
        interpreter = PDFPageInterpreter(manager, device)
        try:
            for page in PDFPage.get_pages(source, check_extractable=True):
                interpreter.process_page(page)
                chars = list(flatten(device.get_result()))
                raw_pages.append(_stream_text(chars))
                used_fonts = {_font_name(char.fontname) for char in chars}
                fonts_by_page.append(_font_resources(page.resources, used_fonts, resolve1))
        finally:
            device.close()

    spatial_pages = []
    flow_pages = []
    with pdfplumber.open(path) as document:
        for index, page in enumerate(document.pages):
            spatial = page.extract_words()
            flow = page.extract_words(use_text_flow=True)
            spatial_pages.append(_words_text(spatial))
            flow_pages.append(_words_text(flow))
            body_size = median([float(char["size"]) for char in page.chars]) if page.chars else 0
            for row in _word_rows(spatial):
                # Keep separate column segments for section and contact checks.
                groups = [[]]
                for word in row:
                    if groups[-1] and word["x0"] - groups[-1][-1]["x1"] >= config["column_min_gutter_pt"]:
                        groups.append([])
                    groups[-1].append(word)
                for group in groups:
                    top = min(word["top"] for word in group)
                    bottom = max(word["bottom"] for word in group)
                    text = " ".join(word["text"] for word in group)
                    region = ("header" if top < config["header_footer_region_pt"] else
                              "footer" if bottom > page.height - config["header_footer_region_pt"] else "body")
                    result.lines.append(TextLine(
                        text, page=index + 1, x0=group[0]["x0"], x1=group[-1]["x1"], top=top,
                        bottom=bottom, region=region,
                        heading_candidate=(bottom - top) > body_size * 1.15 if body_size else False,
                    ))
            finding = _column_check(spatial, flow, raw_pages[index], page.width, index + 1, config,
                                    result.metadata.setdefault("column_order", []))
            if finding:
                result.findings.append(finding)
        result.metadata["page_count"] = len(document.pages)
    result.raw_text = "\n\f\n".join(raw_pages).strip()
    result.spatial_text = "\n\f\n".join(spatial_pages).strip()
    result.flow_text = "\n\f\n".join(flow_pages).strip()
    unembedded = sorted(set().union(*fonts_by_page)) if fonts_by_page else []
    if unembedded:
        result.findings.append(AuditFinding(
            "font_embedding", "warn", "Used PDF fonts are not embedded", ", ".join(unembedded),
            "Embed the used fonts during PDF export, then verify text selection and extracted glyphs.",
        ))
    result.metadata["unembedded_fonts"] = unembedded
    return result
