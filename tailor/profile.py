"""Your work details: clearance, citizenship, work setups and places you can work.

They are not on the resume, but some jobs require them, so the hard flags on the
Fit screen check them. Stored in data/profile.json (git-ignored, never committed).
Anything left unset shows as "check" rather than pass or fail.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

Setup = Literal["onsite", "hybrid", "remote"]


class Profile(BaseModel):
    clearance: str | None = Field(default=None, max_length=40)  # e.g. "Secret"; None = not set
    has_no_clearance: bool = False  # set when you have none, so it fails instead of "check"
    us_citizen: bool | None = None
    work_setups: list[Setup] = []  # empty = not set
    locations: list[str] = []  # cities or regions you can work in; empty = anywhere / not set

    @field_validator("locations")
    @classmethod
    def _locations(cls, v: list[str]) -> list[str]:
        return [x.strip()[:60] for x in v if x and x.strip()][:20]


def load_profile(path: Path) -> Profile:
    try:
        return Profile.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return Profile()


def save_profile(path: Path, profile: Profile) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(profile.model_dump_json(indent=2), encoding="utf-8")
