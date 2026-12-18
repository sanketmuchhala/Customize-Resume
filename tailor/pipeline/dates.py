"""Dates as written on a resume: "April 2024 - January 2025", "June 2023 - Present", "2021 - 2022".

Used for years of experience and for how recently a skill was used. Plain code.
"""

from __future__ import annotations

import re
from datetime import date

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_SEASONS = {"spring": 3, "summer": 6, "fall": 9, "autumn": 9, "winter": 12}
_NOW = re.compile(r"\b(present|current|now|today|ongoing)\b", re.IGNORECASE)
_POINT = re.compile(r"(?:\b([A-Za-z]{3,9})\.?\s+)?((?:19|20)\d{2})\b|\b(\d{1,2})/((?:19|20)\d{2})\b")

Month = tuple[int, int]  # (year, month)


def _index(m: Month) -> int:
    return m[0] * 12 + m[1] - 1


def _points(text: str, end: bool) -> list[Month]:
    out = []
    for m in _POINT.finditer(text):
        if m.group(4):
            month, year = int(m.group(3)), int(m.group(4))
        else:
            word, year = (m.group(1) or "").lower(), int(m.group(2))
            month = _MONTHS.get(word[:3]) or _SEASONS.get(word) or (12 if end else 1)
        if 1 <= month <= 12:
            out.append((year, month))
    return out


def parse_range(text: str | None, today: date | None = None) -> tuple[Month, Month] | None:
    """(start, end) months, both inclusive. None when no date can be read."""
    if not text:
        return None
    today = today or date.today()
    parts = re.split(r"\s+(?:-|–|—|to|until)\s+|\s*[–—]\s*|(?<=\d)\s*-\s*(?=[A-Za-z\d])", text, maxsplit=1)
    starts = _points(parts[0], end=False)
    if not starts:
        return None
    start = starts[0]
    if len(parts) > 1 and _NOW.search(parts[1]):
        end = (today.year, today.month)
    elif len(parts) > 1 and (ends := _points(parts[1], end=True)):
        end = ends[0]
    elif _NOW.search(text):
        end = (today.year, today.month)
    else:  # a single date: that month (or that year)
        end = start if re.search(r"[A-Za-z]{3}", parts[0]) else (start[0], 12)
    if _index(end) < _index(start):
        return None
    return start, end


def end_of(text: str | None, today: date | None = None) -> Month | None:
    r = parse_range(text, today)
    return r[1] if r else None


def years_since(m: Month | None, today: date | None = None) -> float | None:
    if m is None:
        return None
    today = today or date.today()
    return max(0.0, (_index((today.year, today.month)) - _index(m)) / 12)


def months_of_experience(roles: list[tuple[str | None, float]], today: date | None = None) -> float:
    """Weighted months over (dates, weight) pairs. A month two roles share counts once, at the higher weight."""
    best: dict[int, float] = {}
    for dates, weight in roles:
        r = parse_range(dates, today)
        if r is None:
            continue
        for i in range(_index(r[0]), _index(r[1]) + 1):
            best[i] = max(best.get(i, 0.0), weight)
    return sum(best.values())


def is_internship(title: str) -> bool:
    return bool(re.search(r"\b(intern|internship|co-?op|trainee|apprentice)\b", title, re.IGNORECASE))


def recency(years_ago: float | None, half_life: float, floor: float, undated: float) -> float:
    """1 for now, half at half_life years ago, never below floor. `undated` when unknown."""
    if years_ago is None:
        return undated
    return max(floor, 0.5 ** (years_ago / half_life))
