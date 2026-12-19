"""Serializable public results and internal extraction records."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal

Severity = Literal["warn", "fail"]
Status = Literal["pass", "warn", "fail"]


@dataclass(frozen=True)
class AuditFinding:
    check_id: str
    severity: Severity
    title: str
    detail: str
    fix_hint: str


@dataclass
class ATSAuditReport:
    overall_status: Status
    findings: list[AuditFinding]
    raw_extracted_text: str
    # Separate passes remain inspectable instead of silently repairing raw text.
    spatial_extracted_text: str = ""
    text_flow_extracted_text: str = ""
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        """Return JSON-compatible values; no score or fabricated pass percentage."""
        return asdict(self)


@dataclass
class TextLine:
    text: str
    page: int = 1
    x0: float = 0.0
    top: float = 0.0
    x1: float = 0.0
    bottom: float = 0.0
    font_size: float = 0.0
    heading_candidate: bool = False
    region: str = "body"
    empty_bullet: bool = False


@dataclass
class Extraction:
    raw_text: str = ""
    spatial_text: str = ""
    flow_text: str = ""
    lines: list[TextLine] = field(default_factory=list)
    findings: list[AuditFinding] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
