"""How a tailored resume looks, kept apart from what it says.

Content lives in MasterResume / TailoredResume. A Design holds the template, page
size and target, typography and spacing tokens, and per-application layout
overrides (section order, hidden sections and bullets). It is stored inside the
run's TailoredResume, so every snapshot in data/tailor.db carries it and the
master resume is never touched.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

PageSize = Literal["us-letter", "a4"]
PageTarget = Literal[1, 2, "auto"]
Seniority = Literal["entry", "mid", "senior", "exec"]
Locale = Literal["en", "de", "fr", "ar"]
TemplateId = Literal[
    "master_fidelity",
    "classic_harvard",
    "standard_engineering",
    "compact_high_density",
    "structured_left_label",
    "split_deedy",
]

# Page geometry in points (1in = 72pt).
PAGE_POINTS: dict[str, tuple[float, float]] = {"us-letter": (612.0, 792.0), "a4": (595.28, 841.89)}


class Margins(BaseModel):
    top_in: float = Field(0.6, ge=0.3, le=1.5)
    bottom_in: float = Field(0.6, ge=0.3, le=1.5)
    left_in: float = Field(0.6, ge=0.3, le=1.5)
    right_in: float = Field(0.6, ge=0.3, le=1.5)


class Design(BaseModel):
    """Everything about presentation for one application. Safe defaults for old runs."""

    template_id: TemplateId = "master_fidelity"
    page_size: PageSize = "us-letter"
    page_target: PageTarget = "auto"
    seniority: Seniority = "entry"
    locale: Locale = "en"

    # Typography and spacing tokens (used by the HTML templates; master_fidelity keeps the master's own).
    font_family: str = "Calibri"
    body_font_pt: float = Field(10.5, ge=9.0, le=12.0)
    heading_font_pt: float = Field(14.0, ge=11.0, le=18.0)
    line_height: float = Field(1.25, ge=1.0, le=1.6)
    margins: Margins = Margins()
    section_gap_px: float = Field(14.0, ge=0.0, le=32.0)
    bullet_gap_px: float = Field(4.0, ge=0.0, le=12.0)
    accent_color: str = Field("1F2937", pattern=r"^[0-9A-Fa-f]{6}$")
    ultra_compact: bool = False  # opt in to a 9.5pt floor, with a readability warning

    # Layout overrides for this application only.
    section_order: list[str] = []  # empty: the master's order
    hidden_sections: list[str] = []
    hidden_bullets: list[str] = []  # source_ids hidden by the user (tick boxes), never deleted

    def page_points(self) -> tuple[float, float]:
        return PAGE_POINTS[self.page_size]


@dataclass(frozen=True)
class PageAdvice:
    pages: Literal[1, 2]
    compare: bool  # show 1 vs 2 pages side by side
    reason: str


def recommend_pages(years: float, words: int, *, spill: float | None = None,
                    career_change: bool = False) -> PageAdvice:
    """What "auto" should aim for.

    years: relevant experience (from role dates). words: words in the content shown.
    spill: how far content runs onto page 2 at one page (0 to 1), when measured.
    """
    if career_change:
        return PageAdvice(1, False, "Career changers read best on one focused page.")
    if years >= 7 or words >= 700:
        return PageAdvice(2, False, f"{years:.0f}+ years or {words} words of impact supports two pages.")
    if spill is not None and spill < 0.5 and years < 5:
        return PageAdvice(1, False, "Less than half of page 2 would be used; one page reads better.")
    if years < 4.5:
        return PageAdvice(1, False, "Under 5 years of experience: one page.")
    return PageAdvice(1, True, "Around 5 years: compare one and two pages side by side.")


def json_schema() -> dict:
    return Design.model_json_schema()


def write_schema(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(json_schema(), indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":  # uv run python -m tailor.design  (regenerates the JSON Schema)
    from tailor import ROOT

    write_schema(ROOT / "tailor" / "schema" / "design.schema.json")
