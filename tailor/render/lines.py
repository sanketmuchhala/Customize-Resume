"""Font-metric bullet widths and rendered PDF line verification."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import unicodedata
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont
from pypdf import PdfReader

from tailor.models import LayoutTokens, LineMeasurement, MasterResume, ParaStyle, TailoredBullet


class LineMetricsError(RuntimeError):
    pass


def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def _font_dirs() -> list[Path]:
    configured = [Path(p).expanduser() for p in os.environ.get("TAILOR_FONT_DIR", "").split(os.pathsep) if p]
    return configured + [
        Path.home() / "Library" / "Fonts",
        Path("/Library/Fonts"),
        Path("/System/Library/Fonts"),
        Path.home() / ".local" / "share" / "fonts",
        Path("/usr/share/fonts"),
        Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
    ]


@lru_cache(maxsize=1)
def _catalog() -> tuple[tuple[Path, str, str], ...]:
    rows: list[tuple[Path, str, str]] = []
    fc_list = shutil.which("fc-list")
    if fc_list:
        try:
            result = subprocess.run(
                [fc_list, "--format", "%{file}\t%{family}\t%{style}\n"],
                capture_output=True, text=True, timeout=10, check=True,
            )
            for line in result.stdout.splitlines():
                parts = line.split("\t")
                if len(parts) == 3 and Path(parts[0]).is_file():
                    rows.append((Path(parts[0]), parts[1], parts[2]))
        except (OSError, subprocess.SubprocessError):
            pass
    if rows:
        return tuple(rows)
    for directory in _font_dirs():
        if not directory.is_dir():
            continue
        for pattern in ("*.ttf", "*.otf", "*.ttc"):
            for path in directory.rglob(pattern):
                try:
                    family, style = ImageFont.truetype(str(path), 12).getname()
                except OSError:
                    continue
                rows.append((path, family, style))
    return tuple(rows)


@lru_cache(maxsize=128)
def find_font_file(family: str, bold: bool = False, italic: bool = False) -> Path:
    candidates = []
    for path, families, style in _catalog():
        if _norm(family) not in {_norm(f) for f in families.split(",")}:
            continue
        style_folded = style.casefold()
        is_bold = any(word in style_folded for word in ("bold", "black", "heavy"))
        is_italic = any(word in style_folded for word in ("italic", "oblique"))
        score = (is_bold == bold) + (is_italic == italic)
        candidates.append((score, path))
    if not candidates:
        raise LineMetricsError(f"Could not find the actual font file for {family}.")
    return max(candidates, key=lambda item: item[0])[1]


@lru_cache(maxsize=256)
def _font(family: str, size: float, bold: bool, italic: bool):
    path = find_font_file(family, bold, italic)
    return ImageFont.truetype(str(path), max(1, round(size * 4)))


def _text_width(text: str, run, bold_terms: list[str]) -> float:
    regular = _font(run.font, run.size, False, run.italic)
    bold = _font(run.font, run.size, True, run.italic)
    scale = 4
    width = regular.getlength(text) / scale
    for term in bold_terms:
        if term in text:
            width += (bold.getlength(term) - regular.getlength(term)) / scale
    return width


def _style_for(bullet: TailoredBullet, layout: LayoutTokens) -> ParaStyle:
    if bullet.parent_id.startswith("edu."):
        return layout.style("edu_detail")
    if bullet.parent_id.startswith("proj."):
        return layout.style("project_bullet")
    return layout.style("role_bullet")


def available_width(layout: LayoutTokens, style: ParaStyle) -> float:
    return layout.text_width - (style.left_indent or 0.0) - (style.right_indent or 0.0)


def bullet_capacity(bullet: TailoredBullet, layout: LayoutTokens) -> float:
    return available_width(layout, _style_for(bullet, layout))


def measure_bullet(bullet: TailoredBullet, layout: LayoutTokens) -> LineMeasurement:
    style = _style_for(bullet, layout)
    run = style.run("main")
    capacity = available_width(layout, style)
    width = _text_width(bullet.final_text, run, bullet.bold_terms)
    if width <= capacity:
        lines = 1
    else:
        lines = 1
        current = ""
        for word in bullet.final_text.split():
            candidate = f"{current} {word}".strip()
            if current and _text_width(candidate, run, bullet.bold_terms) > capacity:
                lines += 1
                current = word
            else:
                current = candidate
    return LineMeasurement(
        width_points=round(width, 2),
        available_points=round(capacity, 2),
        utilization=round(width / capacity, 4) if capacity else 0.0,
        estimated_lines=lines,
    )


def measure_bullets(bullets: list[TailoredBullet], layout: LayoutTokens) -> None:
    for bullet in bullets:
        if bullet.parent_id != "summary":
            bullet.line = measure_bullet(bullet, layout)


def _squash(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text)
    normalized = re.sub(r"[‐‑‒–—−]", "-", normalized)
    return re.sub(r"[\s•]+", "", normalized)


def _pdf_lines(pdf: Path) -> list[str]:
    return [line.strip() for page in PdfReader(str(pdf)).pages
            for line in (page.extract_text(extraction_mode="layout") or "").splitlines() if line.strip()]


def pdf_line_counts(pdf: Path, bullets: list[TailoredBullet]) -> dict[str, int | None]:
    lines = _pdf_lines(pdf)
    squashed = [_squash(line) for line in lines]
    result: dict[str, int | None] = {}
    for bullet in bullets:
        target = _squash(bullet.final_text)
        found = None
        for start in range(len(squashed)):
            combined = ""
            for end in range(start, min(start + 6, len(squashed))):
                combined += squashed[end]
                if target and target in combined:
                    count = end - start + 1
                    found = count if found is None else min(found, count)
                    break
                if len(combined) > len(target) * 1.5 + 20:
                    break
        result[bullet.source_id] = found
    return result


def max_existing_bullet_characters(pdf: Path) -> int:
    counts = []
    for line in _pdf_lines(pdf):
        stripped = line.strip()
        if stripped.startswith(("•", "")):
            counts.append(len(stripped.lstrip("• ").rstrip()))
    return max(counts, default=0)


def audit_pdf_lines(pdf: Path, t, master: MasterResume) -> tuple[bool, str, int]:
    removed = set(t.policy_dropped_ids) | set(t.dropped_ids)
    bullets = [b for b in t.bullets if b.parent_id != "summary" and b.source_id not in removed]
    measure_bullets(bullets, t.layout)
    counts = pdf_line_counts(pdf, bullets)
    failures = []
    for bullet in bullets:
        actual = counts[bullet.source_id]
        bullet.line = bullet.line.model_copy(update={"actual_lines": actual})
        if actual != 1:
            rendered = "unmapped" if actual is None else f"{actual} lines"
            failures.append(f"{bullet.source_id}: {rendered}, {bullet.line.width_points}/"
                            f"{bullet.line.available_points} pt")
    maximum = max_existing_bullet_characters(pdf)
    detail = ("Every bullet is exactly one rendered line; longest existing single-line bullet: "
              f"{maximum} characters") if not failures else "; ".join(failures)
    return not failures, detail, maximum
