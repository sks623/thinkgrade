from __future__ import annotations

import re
from datetime import date, datetime
from urllib.parse import urljoin

from ..models import SourceEnvelope, now_ist_iso, stable_id
from .base import RateLimiter

PIB_BASE = "https://www.pib.gov.in/"
PRID_RE = re.compile(r"PRID=(\d+)")
PIB_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-IN,en;q=0.9",
    "Referer": PIB_BASE,
}


class PIBScraper:
    """Requests-first PIB scraper.

    Recorder exports showed PIB pages loading slowly and using unstable absolute XPath
    selectors. This scraper avoids replaying browser noise and instead parses release
    links from PIB's public release listing.
    """

    def __init__(self, region: str = "48", language: str = "1", timeout: int = 30) -> None:
        self.region = region
        self.language = language
        self.timeout = timeout
        self.rate_limiter = RateLimiter(0.5)

    def scrape(self, publication_date: str | None = None, limit: int | None = 50) -> list[SourceEnvelope]:
        publication_date = publication_date or date.today().isoformat()
        html = self._get_listing(publication_date)
        release_links = self._extract_release_links(html)
        if limit is not None:
            release_links = release_links[:limit]
        items: list[SourceEnvelope] = []
        for url in release_links:
            self.rate_limiter.wait()
            try:
                article_html = self._get(url)
                item = self._parse_release(article_html, url, publication_date)
                if item:
                    items.append(item)
            except Exception as exc:
                print(f"[WARN] Failed fetching PIB article {url}: {exc}")
                continue
        return items

    def _get(self, url_or_path: str) -> str:
        try:
            import requests
            import time
        except ImportError as exc:
            raise RuntimeError("Install requests to use PIBScraper") from exc

        url = urljoin(PIB_BASE, url_or_path)
        last_exc = None
        for attempt in range(3):
            try:
                response = requests.get(url, timeout=self.timeout, headers=PIB_HEADERS)
                response.raise_for_status()
                return response.content.decode("utf-8", errors="replace")
            except Exception as exc:
                last_exc = exc
                time.sleep(1.0)
        raise last_exc

    def _get_listing(self, publication_date: str) -> str:
        try:
            import requests
            from bs4 import BeautifulSoup
        except ImportError as exc:
            raise RuntimeError("Install requests and beautifulsoup4 to use PIBScraper") from exc

        listing_url = urljoin(PIB_BASE, f"allRel.aspx?reg={self.region}&lang={self.language}")
        session = requests.Session()
        session.headers.update(PIB_HEADERS)
        response = session.get(listing_url, timeout=self.timeout)
        response.raise_for_status()
        soup = BeautifulSoup(response.content.decode("utf-8", errors="replace"), "html.parser")
        form = soup.find("form")
        if not form:
            return response.content.decode("utf-8", errors="replace")

        target = datetime.strptime(publication_date, "%Y-%m-%d").date()
        payload: dict[str, str] = {}
        for field in form.find_all("input"):
            name = field.get("name")
            if name:
                payload[name] = field.get("value", "")
        for field in form.find_all("select"):
            name = field.get("name")
            if not name:
                continue
            selected = field.find("option", selected=True) or field.find("option")
            payload[name] = selected.get("value", "") if selected else ""

        payload.update(
            {
                "__EVENTTARGET": "ctl00$ContentPlaceHolder1$ddlday",
                "__EVENTARGUMENT": "",
                "ctl00$ContentPlaceHolder1$ddlMinistry": "0",
                "ctl00$ContentPlaceHolder1$ddlday": str(target.day),
                "ctl00$ContentPlaceHolder1$ddlMonth": str(target.month),
                "ctl00$ContentPlaceHolder1$ddlYear": str(target.year),
                "ctl00$ContentPlaceHolder1$hydregionid": self.region,
                "ctl00$ContentPlaceHolder1$hydLangid": self.language,
                "ctl00$Bar1$ddlregion": self.region,
                "ctl00$Bar1$ddlLang": self.language,
            }
        )
        posted = session.post(listing_url, data=payload, timeout=self.timeout)
        posted.raise_for_status()
        return posted.content.decode("utf-8", errors="replace")

    def _extract_release_links(self, html: str) -> list[str]:
        links = []
        for match in re.finditer(r'href=["\']([^"\']*(?:PressReleasePage|PressReleaseDetail|Pressreleaseshare)\.aspx\?PRID=(\d+)[^"\']*)["\']', html, flags=re.I):
            prid = match.group(2)
            # Route to PressReleasePage.aspx for pure, clean, JS-independent English release text
            clean_url = f"https://www.pib.gov.in/PressReleasePage.aspx?PRID={prid}"
            links.append(clean_url)
        seen: set[str] = set()
        unique = []
        for link in links:
            if link not in seen:
                seen.add(link)
                unique.append(link)
        return unique

    def _parse_release(self, html: str, url: str, publication_date: str) -> SourceEnvelope | None:
        try:
            from bs4 import BeautifulSoup
        except ImportError as exc:
            raise RuntimeError("Install beautifulsoup4 to use PIBScraper") from exc

        soup = BeautifulSoup(html, "html.parser")
        content_node = soup.select_one(".innner-page-main-about-us-content-right-part") or soup.find("main")
        
        # Extract title from h2/h3 inside content
        title = ""
        if content_node:
            h_tag = content_node.find(["h2", "h3"])
            if h_tag:
                title = h_tag.get_text(" ", strip=True)
        if not title:
            h_tag = soup.find(["h2", "h1"])
            if h_tag:
                title = h_tag.get_text(" ", strip=True)

        raw_text = content_node.get_text("\n", strip=True) if content_node else (soup.body.get_text("\n", strip=True) if soup.body else "")
        if not title and raw_text:
            lines = [l.strip() for l in raw_text.split("\n") if l.strip()]
            for l in lines[:5]:
                if "Ministry" not in l and "Office" not in l and "Posted On" not in l:
                    title = l
                    break
            if not title and lines:
                title = lines[0]

        if not raw_text:
            return None
        prid = PRID_RE.search(url)
        source_id = f"PIB-{prid.group(1) if prid else stable_id(url)}"
        return SourceEnvelope(
            source_id=source_id,
            source_name="PIB",
            source_type="government_press_release",
            tier=1,
            scraped_at=now_ist_iso(),
            publication_date=publication_date,
            title=title or raw_text[:100],
            url=url,
            raw_text=raw_text,
            section="Government",
            category_hint="national_affairs",
            metadata={"region": self.region, "language": self.language, "prid": prid.group(1) if prid else ""},
        )
