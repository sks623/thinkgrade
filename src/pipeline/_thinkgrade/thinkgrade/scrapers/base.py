from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from ..models import SourceEnvelope


class Scraper(Protocol):
    def scrape(self, *args: object, **kwargs: object) -> list[SourceEnvelope]:
        ...


@dataclass
class ScraperHealth:
    source_name: str
    ok: bool
    started_at: str
    finished_at: str
    item_count: int
    errors: list[str] = field(default_factory=list)


class RateLimiter:
    def __init__(self, min_interval_seconds: float) -> None:
        self.min_interval_seconds = min_interval_seconds
        self._last_call = 0.0

    def wait(self) -> None:
        elapsed = time.time() - self._last_call
        delay = self.min_interval_seconds - elapsed
        if delay > 0:
            time.sleep(delay)
        self._last_call = time.time()


def utc_now() -> str:
    return datetime.utcnow().isoformat(timespec="seconds") + "Z"
