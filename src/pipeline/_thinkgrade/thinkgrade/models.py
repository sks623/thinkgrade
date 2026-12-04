from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def now_ist_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def stable_id(*parts: str) -> str:
    normalized = "|".join(part.strip().lower() for part in parts if part)
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:16]


@dataclass
class SourceEnvelope:
    source_id: str
    source_name: str
    source_type: str
    tier: int
    scraped_at: str
    publication_date: str
    title: str
    url: str
    raw_text: str = ""
    raw_pdf_path: str = ""
    page_number: int | None = None
    section: str = ""
    images_extracted: list[str] = field(default_factory=list)
    category_hint: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> None:
        missing = [
            name
            for name in ("source_id", "source_name", "source_type", "scraped_at", "publication_date", "title", "url")
            if not getattr(self, name)
        ]
        if missing:
            raise ValueError(f"Missing required source envelope fields: {', '.join(missing)}")
        if self.tier < 1:
            raise ValueError("tier must be >= 1")
        if not ISO_DATE_RE.match(self.publication_date):
            raise ValueError("publication_date must be YYYY-MM-DD")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "SourceEnvelope":
        return cls(**payload)


@dataclass
class RelevanceVerdict:
    accepted: bool
    score: int
    chapter: str
    reason: str
    confidence: float


@dataclass
class SourceCluster:
    cluster_id: str
    title: str
    sources: list[SourceEnvelope]
    chapter_hint: str = ""


@dataclass
class GeneratedEntry:
    slug: str
    headline: str
    chapter: str
    bluf: str
    bullets: list[str]
    static_points: dict[str, Any]
    sources: list[dict[str, str]]
    qa_passed: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
