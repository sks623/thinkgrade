from dataclasses import asdict
import json
import re
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT_DIR / "thinkgrade-pipeline" / "src"))

from thinkgrade.scrapers.pib import PIBScraper

out_dir = ROOT_DIR / "downloads" / "2026-10-31" / "pib_national"
out_dir.mkdir(parents=True, exist_ok=True)

scraper = PIBScraper(region="48", language="1", timeout=20)
html = scraper._get_listing("2026-10-31")
links = scraper._extract_release_links(html)
print(f"Total National English PIB releases for 2026-10-31: {len(links)}")

count = 0
for idx, url in enumerate(links, 1):
    m = re.search(r"PRID=(\d+)", url)
    prid = m.group(1) if m else str(idx)
    
    existing = list(out_dir.glob(f"*{prid}*.json"))
    if existing:
        count += 1
        continue

    try:
        scraper.rate_limiter.wait()
        art_html = scraper._get(url)
        item = scraper._parse_release(art_html, url, "2026-10-31")
        if item:
            slug = re.sub(r"[^a-zA-Z0-9]+", "_", item.title.lower())[:30].strip("_")
            f_path = out_dir / f"PRID_{prid}_{slug}.json"
            data = asdict(item)
            data["document_id"] = prid
            data["headline"] = item.title
            data["full_text"] = item.raw_text
            f_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            count += 1
            if count % 10 == 0 or count == len(links):
                print(f"  Scraped {count}/{len(links)} releases...")
    except Exception as e:
        print(f"  [ERR] {url}: {e}")

saved_files = list(out_dir.glob("*.json"))
print(f"[SUCCESS] Total PIB releases saved in {out_dir}: {len(saved_files)}")
