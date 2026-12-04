from __future__ import annotations

import re
from pathlib import Path
from typing import Any

try:
    import fitz  # PyMuPDF
except ImportError:
    fitz = None


def clean_page_text(raw_text: str) -> str:
    """Clean extracted page text, normalizing whitespace and linebreaks."""
    lines = []
    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue
        # Strip common ads or boilerplate headers
        if re.search(r"^(epaper|downloaded from|printed from|advertisement)\b", line, re.I):
            continue
        lines.append(line)
    text = "\n".join(lines)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_indian_express_pages(pdf_path: Path, target_date: str) -> list[dict[str, Any]]:
    """Extract individual pages from Indian Express PDF, tracking page numbers."""
    if not pdf_path or not pdf_path.exists():
        print(f"[WARN] Indian Express PDF not found: {pdf_path}")
        return []

    if fitz is None:
        raise RuntimeError("PyMuPDF (fitz) is required to process Indian Express PDF.")

    items: list[dict[str, Any]] = []
    doc = fitz.open(pdf_path)
    total_pages = len(doc)
    print(f"[INFO] Processing Indian Express PDF: {pdf_path.name} ({total_pages} pages)...")

    for i in range(total_pages):
        page_num = i + 1
        page = doc[i]
        raw_text = page.get_text("text")
        cleaned = clean_page_text(raw_text)

        if len(cleaned) < 100:
            continue  # Skip nearly blank/pure ad pages

        # Infer section if present in the first few lines
        first_lines = cleaned.splitlines()[:6]
        header_text = " ".join(first_lines)
        section = "General News"
        if re.search(r"\b(explained|the big story)\b", header_text, re.I):
            section = "Explained"
        elif re.search(r"\b(editorial|opinion|ideas)\b", header_text, re.I):
            section = "Editorial / Opinion"
        elif re.search(r"\b(economy|business|markets)\b", header_text, re.I):
            section = "Economy"
        elif re.search(r"\b(world|international|global)\b", header_text, re.I):
            section = "World"
        elif re.search(r"\b(nation|delhi|national)\b", header_text, re.I):
            section = "National"

        # Extract top headline
        headline = first_lines[0] if first_lines else f"Page {page_num} Report"
        if len(headline) > 120:
            headline = headline[:117] + "..."

        items.append(
            {
                "item_id": f"ie_{target_date}_p{page_num}",
                "source": "Indian Express",
                "publication_date": target_date,
                "page_number": str(page_num),
                "document_id": None,
                "section": section,
                "headline": f"Page {page_num}: {headline}",
                "full_text": cleaned,
            }
        )

    doc.close()
    print(f"[SUCCESS] Extracted {len(items)} usable pages from Indian Express.")
    return items


def batch_non_newspaper_items(items: list[dict[str, Any]], batch_size: int = 10) -> list[list[dict[str, Any]]]:
    """Batch PIB and Twitter items into packets of up to 10 items.

    Rule: 1-10 items -> 1 batch, 11-20 -> 2 batches, 21-30 -> 3 batches.
    """
    if not items:
        return []
    batches = []
    for i in range(0, len(items), batch_size):
        batches.append(items[i : i + batch_size])
    return batches


def format_input_items_for_filter(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ensure all items strictly conform to the Stage 1 input format."""
    formatted = []
    for it in items:
        formatted.append(
            {
                "item_id": str(it.get("item_id")),
                "source": str(it.get("source")),
                "publication_date": str(it.get("publication_date")),
                "page_number": it.get("page_number"),
                "document_id": it.get("document_id"),
                "section": it.get("section") or None,
                "headline": str(it.get("headline", "Untitled")),
                "full_text": str(it.get("full_text", "")),
            }
        )
    return formatted
