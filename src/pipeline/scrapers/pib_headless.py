from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent.parent.parent
THINKGRADE_SRC_DIR = ROOT_DIR / "thinkgrade-pipeline" / "src"
FALLBACK_THINKGRADE_DIR = ROOT_DIR / "src" / "pipeline" / "_thinkgrade"
for _candidate in (THINKGRADE_SRC_DIR, FALLBACK_THINKGRADE_DIR):
    if _candidate.is_dir() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

from thinkgrade.scrapers.pib import PIBScraper


def scrape_national_pib(target_date: str, limit: int | None = None) -> list[dict[str, Any]]:
    """Scrape National PIB releases using the existing thinkgrade PIBScraper with disk caching."""
    import json
    cache_dir = ROOT_DIR / "downloads" / target_date
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"pib_national_{target_date}.json"

    if cache_file.exists() and cache_file.stat().st_size > 100:
        try:
            cached_data = json.loads(cache_file.read_text(encoding="utf-8"))
            if cached_data:
                print(f"[INFO] Loaded {len(cached_data)} National PIB releases from disk cache: {cache_file.name}")
                return cached_data
        except Exception:
            pass

    print(f"[INFO] Running existing ThinkGrade PIBScraper (Region 48 / National English) for {target_date}...")
    scraper = PIBScraper(region="48", language="1")
    envelopes = scraper.scrape(publication_date=target_date, limit=limit)
    print(f"[SUCCESS] Existing PIBScraper returned {len(envelopes)} National release(s).")

    items: list[dict[str, Any]] = []
    for env in envelopes:
        prid = env.metadata.get("prid") or env.source_id.replace("PIB-", "")
        items.append(
            {
                "item_id": env.source_id,
                "source": "PIB",
                "publication_date": env.publication_date or target_date,
                "page_number": None,
                "document_id": prid,
                "section": env.section or "Government",
                "headline": env.title,
                "full_text": env.raw_text,
                "url": env.url,
            }
        )
    if items:
        cache_file.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[INFO] Cached {len(items)} National PIB releases to: {cache_file.name}")
    return items


def scrape_odisha_pib(target_date: str, limit: int | None = None) -> list[dict[str, Any]]:
    """Scrape Odisha PIB releases using the existing thinkgrade PIBScraper."""
    print(f"[INFO] Running existing ThinkGrade PIBScraper (Region 21 / Bhubaneswar) for {target_date}...")
    scraper = PIBScraper(region="21", language="1")
    envelopes = scraper.scrape(publication_date=target_date, limit=limit)
    print(f"[SUCCESS] Existing PIBScraper returned {len(envelopes)} Odisha release(s).")

    items: list[dict[str, Any]] = []
    for env in envelopes:
        prid = env.metadata.get("prid") or env.source_id.replace("PIB-", "")
        items.append(
            {
                "item_id": env.source_id,
                "source": "PIB Odisha",
                "publication_date": env.publication_date or target_date,
                "page_number": None,
                "document_id": prid,
                "section": env.section or "Odisha State",
                "headline": env.title,
                "full_text": env.raw_text,
                "url": env.url,
            }
        )
    return items
