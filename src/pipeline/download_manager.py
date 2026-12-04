from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from .config import ROOT_DIR

DOWNLOADS_DIR = ROOT_DIR / "downloads"


def organize_and_save_downloads(
    target_date: str,
    ie_pdf: Path | None,
    ie_pages: list[dict[str, Any]],
    national_pib: list[dict[str, Any]],
    odisha_pib: list[dict[str, Any]],
    odisha_updates: list[dict[str, Any]],
) -> dict[str, Any]:
    """Save all acquired raw sources into clean, human-inspectable separate download folders."""
    base_dir = DOWNLOADS_DIR / target_date
    ie_dir = base_dir / "indian_express"
    nat_pib_dir = base_dir / "pib_national"
    odi_pib_dir = base_dir / "pib_odisha"
    odi_upd_dir = base_dir / "odisha_updates"

    for d in (ie_dir, nat_pib_dir, odi_pib_dir, odi_upd_dir):
        d.mkdir(parents=True, exist_ok=True)

    summary: dict[str, Any] = {
        "target_date": target_date,
        "folders": {
            "indian_express": str(ie_dir),
            "pib_national": str(nat_pib_dir),
            "pib_odisha": str(odi_pib_dir),
            "odisha_updates": str(odi_upd_dir),
        },
        "counts": {},
    }

    # 1. Indian Express
    if ie_pdf and ie_pdf.exists():
        dest_pdf = ie_dir / f"indian_express_{target_date}.pdf"
        if not dest_pdf.exists() or dest_pdf.stat().st_size != ie_pdf.stat().st_size:
            shutil.copy2(ie_pdf, dest_pdf)

        pages_dir = ie_dir / "extracted_pages"
        pages_dir.mkdir(parents=True, exist_ok=True)
        for page in ie_pages:
            p_num = page.get("page_number", "0")
            txt_file = pages_dir / f"page_{p_num.zfill(2)}.txt"
            txt_file.write_text(page.get("full_text", ""), encoding="utf-8")

        summary["counts"]["indian_express_pages"] = len(ie_pages)
        summary["counts"]["indian_express_pdf"] = str(dest_pdf.name)

    # 2. National PIB
    for item in national_pib:
        prid = item.get("document_id") or "doc"
        headline = item.get("headline", "release")
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", headline[:45]).strip("_").lower()
        base_name = f"PRID_{prid}_{slug}"

        (nat_pib_dir / f"{base_name}.txt").write_text(
            f"TITLE: {headline}\nMINISTRY: {item.get('section', '')}\nPRID: {prid}\nURL: {item.get('url', '')}\n\n"
            f"{item.get('full_text', '')}",
            encoding="utf-8",
        )
        (nat_pib_dir / f"{base_name}.json").write_text(
            json.dumps(item, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    summary["counts"]["pib_national"] = len(national_pib)

    # 3. Odisha PIB
    for item in odisha_pib:
        prid = item.get("document_id") or "doc"
        headline = item.get("headline", "release")
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", headline[:45]).strip("_").lower()
        base_name = f"PRID_{prid}_{slug}"

        (odi_pib_dir / f"{base_name}.txt").write_text(
            f"TITLE: {headline}\nMINISTRY: {item.get('section', '')}\nPRID: {prid}\nURL: {item.get('url', '')}\n\n"
            f"{item.get('full_text', '')}",
            encoding="utf-8",
        )
        (odi_pib_dir / f"{base_name}.json").write_text(
            json.dumps(item, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    summary["counts"]["pib_odisha"] = len(odisha_pib)

    # 4. Odisha Updates
    for item in odisha_updates:
        item_id = item.get("item_id", "update")
        headline = item.get("headline", "announcement")
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", headline[:45]).strip("_").lower()
        base_name = f"{item_id[:30]}_{slug}"

        (odi_upd_dir / f"{base_name}.txt").write_text(
            f"TITLE: {headline}\nSOURCE: {item.get('source', '')}\nURL: {item.get('url', '')}\n\n"
            f"{item.get('full_text', '')}",
            encoding="utf-8",
        )
        (odi_upd_dir / f"{base_name}.json").write_text(
            json.dumps(item, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    summary["counts"]["odisha_updates"] = len(odisha_updates)

    # Save manifest
    manifest_file = base_dir / "download_manifest.json"
    manifest_file.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary
