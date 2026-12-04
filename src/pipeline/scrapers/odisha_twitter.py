from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0 Safari/537.36"
    ),
    "Accept-Language": "en-IN,en;q=0.9",
}


def _scrape_odisha_gov_portal(target_date: str) -> list[dict[str, Any]]:
    """Scrape official Odisha Government state-news portal for target_date."""
    print(f"[INFO] Fetching Odisha Gov state-news for {target_date}...")
    url = "https://odisha.gov.in/en/state-news"
    items: list[dict[str, Any]] = []
    try:
        r = requests.get(url, headers=HEADERS, timeout=25)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        rows = soup.select("table tr")

        target_dt = datetime.strptime(target_date, "%Y-%m-%d").date()
        target_slash_1 = target_dt.strftime("%d/%m/%Y")
        target_slash_2 = f"{target_dt.day}/{target_dt.month}/{target_dt.year}"

        for row in rows:
            cells = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"])]
            if len(cells) < 4:
                continue
            date_cell = cells[2].strip()
            # Match date
            if date_cell not in (target_slash_1, target_slash_2):
                continue

            title = cells[1].strip()
            dept = cells[3].strip()
            link_node = row.find("a", href=True)
            href = urljoin("https://odisha.gov.in", link_node["href"]) if link_node else url

            # Generate item
            slug = re.sub(r"[^a-zA-Z0-9]+", "_", title[:50]).strip("_").lower()
            items.append(
                {
                    "item_id": f"odisha_gov_{target_date}_{slug}",
                    "source": "Odisha Official",
                    "publication_date": target_date,
                    "page_number": None,
                    "document_id": None,
                    "section": dept or "Odisha State",
                    "headline": title,
                    "full_text": f"Odisha Government ({dept}): {title}\nPublished on {date_cell}.\nDetails/URL: {href}",
                    "url": href,
                }
            )
        print(f"[INFO] Found {len(items)} Odisha Gov official items for {target_date}.")
    except Exception as exc:
        print(f"[WARN] Failed to scrape Odisha Gov state-news: {exc}")

    return items


def scrape_odisha_twitter(target_date: str, limit: int = 15) -> list[dict[str, Any]]:
    """Scrape Odisha official Twitter updates (@IPR_Odisha, @CMO_Odisha).

    Attempts Playwright headless scraper first, falling back to official government portal.
    """
    items: list[dict[str, Any]] = []

    # Attempt Playwright headless Twitter scraper
    handles = ["IPR_Odisha", "CMO_Odisha"]
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-gpu"])
            context = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36",
                locale="en-IN",
            )
            page = context.new_page()

            for handle in handles:
                try:
                    profile_url = f"https://x.com/{handle}"
                    print(f"[INFO] Checking {profile_url} via Playwright...")
                    page.goto(profile_url, timeout=20000, wait_until="domcontentloaded")
                    time.sleep(3)

                    # Look for tweet articles
                    articles = page.query_selector_all("article")
                    print(f"[INFO] Found {len(articles)} tweet card(s) for @{handle}.")

                    for art in articles[:limit]:
                        text = art.inner_text()
                        if not text or len(text.strip()) < 20:
                            continue
                        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
                        headline = lines[0] if lines else f"Update from @{handle}"
                        slug = re.sub(r"[^a-zA-Z0-9]+", "_", headline[:40]).strip("_").lower()

                        items.append(
                            {
                                "item_id": f"odisha_twitter_{target_date}_{handle}_{slug}",
                                "source": f"Twitter @{handle}",
                                "publication_date": target_date,
                                "page_number": None,
                                "document_id": None,
                                "section": "Odisha Affairs",
                                "headline": headline[:150],
                                "full_text": text,
                                "url": f"https://x.com/{handle}",
                            }
                        )
                except Exception as h_exc:
                    print(f"[WARN] Failed fetching @{handle}: {h_exc}")

            browser.close()
    except Exception as exc:
        print(f"[WARN] Playwright Twitter scraper encountered issue: {exc}")

    # Fallback / augment with official Odisha state announcements
    gov_items = _scrape_odisha_gov_portal(target_date)
    items.extend(gov_items)

    print(f"[SUCCESS] Total Odisha updates collected for {target_date}: {len(items)}")
    return items
