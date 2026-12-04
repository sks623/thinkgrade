from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
import pandas as pd
import requests

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.pipeline.config import (
    DATA_DIR,
    DEEPSEEK_API_KEY,
    DEEPSEEK_ENDPOINT,
    OUTPUTS_DIR,
    STAGE1_MODELS,
    ZAI_API_KEY,
    ZAI_ENDPOINT,
)
from src.pipeline.new_filter_runner import clean_json_str, parse_json_resilient

TARGET_IE_DATE = "2026-11-01"
TARGET_PIB_DATE = "2026-10-31"

SPEC_FILE = ROOT_DIR / "new filtering.md"


def get_filter_prompts() -> tuple[str, str]:
    text = SPEC_FILE.read_text(encoding="utf-8")
    pib_marker = "From, that will listen to the PIB is."
    ie_part = text[text.find("<role>"):text.find(pib_marker)].strip()
    ie_part = ie_part.replace("{{TARGET_DATE}}", TARGET_IE_DATE)

    tail_marker = "But for testing, currently, the filtering will be sent"
    pib_part = text[text.find("<role>", text.find(pib_marker)):text.find(tail_marker)].strip()
    pib_part = pib_part.replace("{{TARGET_DATE}}", TARGET_PIB_DATE)

    return ie_part, pib_part


IE_FILTER_PROMPT, PIB_FILTER_PROMPT = get_filter_prompts()

# User's exact verbatim extraction system prompt
EXTRACTION_SYSTEM_PROMPT = """ROLE
You are a verbatim newspaper transcription engine. You do not summarize, rewrite, correct, translate, classify, or judge relevance. You copy printed text exactly as it appears, for the specific articles listed below, and nothing else.

INPUT FOR THIS BATCH
- Batch ID: {{BATCH_ID}}
- Pages supplied (3 pages): {{PAGE_NUMBERS}}
- Expected edition date: {{EXPECTED_DATE}}
- TARGET ARTICLES (selected by the filtering stage; extract ONLY these):
{{TARGET_ARTICLES}}
  Each entry has: article_id, printed_page, headline (and optionally the first words of the body).
- OPEN CONTINUATIONS carried over from the previous batch (articles whose start was already extracted and whose rest may appear in these pages):
{{OPEN_CONTINUATIONS}}
  Each entry has: article_id, headline, continues_on_page.

STEP 1: READ THE EDITION DATE
Read the masthead or page header and report the printed day and date exactly as shown (e.g. "FRIDAY, OCTOBER 30, 2026"). If it differs from the expected edition date, still extract, but set "date_mismatch": true. Do not guess a date that is not printed.

STEP 2: LOCATE THE TARGET ARTICLES
Match each target to an article in these pages by headline and page. A headline may be slightly different in print (line breaks, hyphenation); match on meaning, not exact characters.
- If a target is not on these pages, do not search your memory or invent it. List its article_id under "not_found".
- If it matches an open continuation, extract only the continued portion (see Step 4).
- Never extract an article that is not in TARGET ARTICLES or OPEN CONTINUATIONS, however interesting it looks.

STEP 3: WHAT COUNTS AS THE ARTICLE
Include, in this order: headline, sub-headline/standfirst, byline, dateline, body text.
Exclude entirely:
- advertisements, advertorials, classifieds, tender notices
- pull quotes (a sentence from the body repeated in large type)
- photo captions, infographic or chart text, "also read" boxes, sidebars belonging to a different story
- page headers/footers, page numbers, section labels
- text of neighbouring articles
Record "CONTINUED ON PAGE X" and "continued from page X" markers as metadata only; never put them in the body.

STEP 4: HANDLE ARTICLES THAT SPAN PAGES
- If the jump page is within these 3 pages, join the parts in reading order into one body.
- If the article continues on a page NOT in this batch, extract what is here, set "part": "start" and "continues_on_page": X.
- If this batch holds the continuation of an open article, set "part": "continuation" and "continues_from_page": X, and extract only that portion.
- Otherwise set "part": "full".

STEP 5: TRANSCRIPTION RULES (RAW TEXT ONLY)
- Read each column top to bottom, then move to the next column. Never read across columns.
- Copy words, spelling, capitalization, numbers, currency symbols, units, punctuation and quotation marks exactly as printed. Do not fix typos, spacing, or capitalization, and do not expand abbreviations.
- Only two edits are allowed: (a) rejoin a word split by a line-end hyphen ("cam-" + "paigner" becomes "campaigner"; keep genuine hyphens like "next-gen"); (b) remove line breaks inside a paragraph.
- Keep paragraph breaks as blank lines. Add no markdown, bold, bullets, headings, or other formatting to the body.
- Do not summarize, shorten, paraphrase, or "complete" a sentence that is cut off. Stop where the print stops.
- If a span is illegible or damaged, write [[UNREADABLE]] in its place. Never guess missing words, names, or figures.
- Do not report word counts. The pipeline calculates them.

STEP 6: STATUS CHECK
For each extracted article set "status":
- "complete": the article starts and ends in the pages you extracted from
- "partial": it starts or ends outside this batch (use part and continues_* fields)
- "damaged": any [[UNREADABLE]] span is present
Add short, factual entries to "warnings" for structural problems only (e.g. "headline matches two articles", "body ends mid-sentence with no jump marker"). No commentary on content.

OUTPUT
Return ONLY valid JSON. No text before or after. No code fences.
{
  "batch_id": "",
  "printed_date": "",
  "date_mismatch": false,
  "articles": [
    {
      "article_id": "",
      "printed_page": 0,
      "headline": "",
      "subheadline": "",
      "byline": "",
      "dateline": "",
      "body": "",
      "part": "full | start | continuation",
      "continues_on_page": null,
      "continues_from_page": null,
      "status": "complete | partial | damaged",
      "warnings": []
    }
  ],
  "not_found": [],
  "open_continuations_out": [
    {"article_id": "", "headline": "", "continues_on_page": 0}
  ]
}
Use "" for missing text fields and null for missing page numbers. Output each article_id at most once per batch; never duplicate an article.
"""


def call_deepseek_filter(system_prompt: str, user_payload: str, timeout: int = 45) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {DEEPSEEK_API_KEY}", "Content-Type": "application/json"}
    body = {
        "model": STAGE1_MODELS["deepseek"],
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_payload},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.1,
    }
    r = requests.post(DEEPSEEK_ENDPOINT, headers=headers, json=body, timeout=timeout)
    r.raise_for_status()
    content = r.json()["choices"][0]["message"]["content"]
    return parse_json_resilient(content)


def call_glm_extraction(prompt_text: str, timeout: int = 90) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {ZAI_API_KEY}", "Content-Type": "application/json"}
    body = {
        "model": STAGE1_MODELS["glm"],
        "messages": [
            {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
            {"role": "user", "content": prompt_text},
        ],
        "thinking": {"type": "enabled"},
        "reasoning_effort": "high",
        "temperature": 0.0,
    }
    r = requests.post(ZAI_ENDPOINT, headers=headers, json=body, timeout=timeout)
    r.raise_for_status()
    content = r.json()["choices"][0]["message"]["content"]
    return parse_json_resilient(content)


# =========================================================================
# PHASE 1: FILTERING (DEEPSEEK ONLY)
# =========================================================================

def run_deepseek_filtering() -> tuple[list[dict[str, Any]], Path, Path]:
    print("\n" + "=" * 60)
    print(f"PHASE 1: RUNNING DEEPSEEK-ONLY FILTERING FOR {TARGET_IE_DATE}")
    print("=" * 60)

    all_filter_results: list[dict[str, Any]] = []

    # 1. Filter Indian Express 2026-11-01 (24 pages)
    ep_dir = ROOT_DIR / "downloads" / TARGET_IE_DATE / "indian_express" / "extracted_pages"
    page_files = sorted(ep_dir.glob("page_*.txt"))
    print(f"\n[DEEPSEEK] Filtering {len(page_files)} Indian Express pages for {TARGET_IE_DATE}...")

    for pf in page_files:
        text = pf.read_text(encoding="utf-8").strip()
        if len(text) < 250:
            print(f"  Page {pf.name}: Skipped (short advertisement / photo page)")
            continue

        match = re.search(r"page_(\d+)", pf.name)
        p_no = str(int(match.group(1))) if match else "1"
        user_input = f"publication_date: {TARGET_IE_DATE}\n[PAGE NUMBER: {p_no}]\n{text}"

        try:
            res = call_deepseek_filter(IE_FILTER_PROMPT, user_input, timeout=45)
            arts = res.get("articles", [])
            for a in arts:
                a["source"] = "Indian Express"
                if not a.get("page_no"):
                    a["page_no"] = p_no
                all_filter_results.append(a)
            print(f"  Page {p_no}: Extracted & scored {len(arts)} article(s).")
        except Exception as e:
            print(f"  Page {p_no}: [WARN] Error: {e}. Retrying with excerpt...")
            try:
                res = call_deepseek_filter(IE_FILTER_PROMPT, user_input[:5000], timeout=40)
                arts = res.get("articles", [])
                for a in arts:
                    a["source"] = "Indian Express"
                    if not a.get("page_no"):
                        a["page_no"] = p_no
                    all_filter_results.append(a)
                print(f"  Page {p_no}: Extracted {len(arts)} article(s) on retry.")
            except Exception as e2:
                print(f"  Page {p_no}: [ERROR] Skipped: {e2}")

    # 2. Filter National PIB 2026-10-31 (49 releases)
    pib_dir = ROOT_DIR / "downloads" / TARGET_PIB_DATE / "pib_national"
    pib_files = sorted(pib_dir.glob("*.json"))
    print(f"\n[DEEPSEEK] Filtering {len(pib_files)} National PIB releases for {TARGET_PIB_DATE}...")

    pib_docs = []
    for pf in pib_files:
        try:
            d = json.loads(pf.read_text(encoding="utf-8"))
            pib_docs.append(d)
        except Exception:
            pass

    batch_size = 10
    for i in range(0, len(pib_docs), batch_size):
        batch = pib_docs[i : i + batch_size]
        batch_num = (i // batch_size) + 1
        doc_payload = []
        for d in batch:
            doc_id = str(d.get("document_id") or d.get("source_id") or "")
            doc_payload.append({
                "document_id": doc_id,
                "publication_date": TARGET_PIB_DATE,
                "ministry": d.get("section") or "Government of India",
                "headline": d.get("headline") or d.get("title") or "Untitled",
                "full_text": (d.get("full_text") or d.get("raw_text") or "")[:2000],
            })

        user_input = json.dumps({"target_date": TARGET_PIB_DATE, "documents": doc_payload}, ensure_ascii=False)
        try:
            res = call_deepseek_filter(PIB_FILTER_PROMPT, user_input, timeout=45)
            docs = res.get("documents", [])
            for doc in docs:
                doc["source"] = "PIB"
                all_filter_results.append(doc)
            print(f"  PIB Batch {batch_num}: Evaluated {len(docs)} release(s).")
        except Exception as e:
            print(f"  PIB Batch {batch_num}: [WARN] Error: {e}")

    # Save Filter Cache
    cache_dir = DATA_DIR / "new_filtered" / TARGET_IE_DATE
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / "deepseek_filtered.json"
    cache_file.write_text(json.dumps(all_filter_results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n[SUCCESS] Saved {len(all_filter_results)} DeepSeek filtered items to {cache_file}")

    # Build Excel and CSV
    rows = []
    for idx, item in enumerate(all_filter_results, 1):
        src = item.get("source", "Indian Express")
        loc = str(item.get("page_no") or item.get("document_id") or "")
        hl = item.get("headline", "Untitled").strip()
        cat = item.get("category", "Other")
        score = item.get("score", 0)
        dec = str(item.get("decision", "REJECTED")).upper()
        art_id = f"IE_{loc}_{idx:03d}" if src == "Indian Express" else f"PIB_{loc}"
        item["article_id"] = art_id

        rows.append({
            "Article ID": art_id,
            "Source": src,
            "Page / Doc ID": loc,
            "Headline": hl,
            "Category": cat,
            "DeepSeek Score": score,
            "DeepSeek Decision": dec,
        })

    # Sort: ALLOWED first, then by score descending, then source
    rows.sort(key=lambda x: (0 if x["DeepSeek Decision"] == "ALLOWED" else 1, -int(x["DeepSeek Score"]) if str(x["DeepSeek Score"]).isdigit() else 0, x["Source"]))

    df = pd.DataFrame(rows)
    out_dir = OUTPUTS_DIR / TARGET_IE_DATE
    out_dir.mkdir(parents=True, exist_ok=True)

    csv_path = out_dir / "filtering_results_deepseek.csv"
    excel_path = out_dir / "filtering_results_deepseek.xlsx"

    df.to_csv(csv_path, index=False, encoding="utf-8-sig")
    print(f"[SUCCESS] Filter CSV saved: {csv_path}")

    # Build Styled Excel
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "DeepSeek Article Filtering"

    font_header = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    font_bold = Font(name="Calibri", size=10, bold=True)
    font_regular = Font(name="Calibri", size=10)

    fill_header = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    fill_allowed = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
    fill_rejected = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")

    border_thin = Border(
        left=Side(style="thin", color="CBD5E1"),
        right=Side(style="thin", color="CBD5E1"),
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="thin", color="CBD5E1"),
    )

    ws.merge_cells("A1:G1")
    ws["A1"] = f"THINKGRADE DAILY CURRENT AFFAIRS — DEEPSEEK ARTICLE FILTERING DOSSIER"
    ws["A1"].font = Font(name="Calibri", size=14, bold=True, color="1E3A8A")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 28

    ws.merge_cells("A2:G2")
    ws["A2"] = f"Date: {TARGET_IE_DATE} | Indian Express (01-11-2026, 24 Pages) & National PIB (31-10-2026, 49 Releases) | Model: DeepSeek-V4.1-Flash"
    ws["A2"].font = Font(name="Calibri", size=10, italic=True, color="475569")
    ws["A2"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[2].height = 20

    headers = list(df.columns)
    ws.append(headers)
    ws.row_dimensions[3].height = 24

    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=3, column=col_idx)
        cell.fill = fill_header
        cell.font = font_header
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border_thin

    for row_idx, r_data in enumerate(df.values.tolist(), start=4):
        ws.append(r_data)
        ws.row_dimensions[row_idx].height = 20
        for col_idx in range(1, len(r_data) + 1):
            c = ws.cell(row=row_idx, column=col_idx)
            c.font = font_regular
            c.border = border_thin
            val_str = str(c.value or "")

            if col_idx in [1, 2, 3, 5, 6, 7]:
                c.alignment = Alignment(horizontal="center", vertical="center")
            else:
                c.alignment = Alignment(horizontal="left", vertical="center")

            if val_str == "ALLOWED":
                c.fill = fill_allowed
                c.font = Font(name="Calibri", size=10, bold=True, color="15803D")
            elif val_str == "REJECTED":
                c.fill = fill_rejected
                c.font = Font(name="Calibri", size=10, color="64748B")

    col_widths = {"A": 16, "B": 16, "C": 14, "D": 52, "E": 24, "F": 15, "G": 18}
    for col_letter, width in col_widths.items():
        ws.column_dimensions[col_letter].width = width

    ws.freeze_panes = "A4"
    ws.auto_filter.ref = f"A3:G{len(df) + 3}"
    wb.save(excel_path)
    print(f"[SUCCESS] Filter Excel saved: {excel_path} ({excel_path.stat().st_size / 1024:.1f} KB)")

    return all_filter_results, excel_path, csv_path


# =========================================================================
# PHASE 2: GLM-5.3-FLASH 3-PAGE BATCH EXTRACTION
# =========================================================================

def run_glm_extraction_3page_batches(filter_results: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], Path]:
    print("\n" + "=" * 60)
    print(f"PHASE 2: RUNNING GLM-5.3-FLASH EXTRACTION (3 PAGES PER BATCH)")
    print("=" * 60)

    ep_dir = ROOT_DIR / "downloads" / TARGET_IE_DATE / "indian_express" / "extracted_pages"
    all_pages = sorted(ep_dir.glob("page_*.txt"))
    total_pages = len(all_pages)
    print(f"Total Indian Express pages to process in 3-page batches: {total_pages} pages")

    ie_allowed = [x for x in filter_results if x.get("source") == "Indian Express" and x.get("decision") == "ALLOWED"]
    print(f"Total ALLOWED Indian Express articles to extract: {len(ie_allowed)}")

    # Group into exact 3-page batches: (1-3, 4-6, 7-9, ...)
    batches = []
    for i in range(0, total_pages, 3):
        batch_pages = all_pages[i : i + 3]
        p_nums = [int(re.search(r"page_(\d+)", p.name).group(1)) for p in batch_pages]
        batch_id = f"batch_{(i//3)+1:02d}_p{p_nums[0]:02d}-p{p_nums[-1]:02d}"
        
        # Match target articles whose page falls in these 3 pages
        target_arts = []
        for art in ie_allowed:
            p_str = str(art.get("page_no", "1")).split(",")[0].strip()
            p_val = int(p_str) if p_str.isdigit() else 1
            if p_val in p_nums:
                target_arts.append({
                    "article_id": art.get("article_id") or f"IE_{p_val}_{len(target_arts)+1:02d}",
                    "printed_page": p_val,
                    "headline": art.get("headline", ""),
                    "category": art.get("category", ""),
                })

        batches.append({
            "batch_id": batch_id,
            "page_numbers": p_nums,
            "page_files": batch_pages,
            "target_articles": target_arts,
        })

    print(f"Constructed {len(batches)} batches of 3 pages each:")
    for b in batches:
        print(f"  {b['batch_id']}: Pages {b['page_numbers']} | Targets: {len(b['target_articles'])} article(s)")

    all_extracted_articles: list[dict[str, Any]] = []
    open_continuations_carried: list[dict[str, Any]] = []

    for b_idx, b in enumerate(batches, 1):
        print(f"\n[{b_idx}/{len(batches)}] Processing {b['batch_id']} (Pages {b['page_numbers']})...")
        
        if not b["target_articles"] and not open_continuations_carried:
            print("  No target articles or open continuations on these 3 pages. Skipping API call.")
            continue

        # Build 3-page text content
        page_texts_combined = []
        for pf in b["page_files"]:
            match = re.search(r"page_(\d+)", pf.name)
            p_num = match.group(1) if match else "0"
            page_texts_combined.append(f"--- PAGE {p_num} ---\n{pf.read_text(encoding='utf-8')}")
        combined_text = "\n\n".join(page_texts_combined)

        target_json_str = json.dumps(b["target_articles"], indent=2)
        open_cont_str = json.dumps(open_continuations_carried, indent=2)

        prompt_input = f"""INPUT FOR THIS BATCH:
- Batch ID: {b['batch_id']}
- Pages supplied (3 pages): {b['page_numbers']}
- Expected edition date: {TARGET_IE_DATE}
- TARGET ARTICLES:
{target_json_str}

- OPEN CONTINUATIONS:
{open_cont_str}

NEWSPAPER PAGE TEXT:
{combined_text}
"""
        try:
            print(f"  Calling Z.AI GLM-5.3-Flash (reasoning_effort='high') on {len(b['target_articles'])} target(s)...")
            res = call_glm_extraction(prompt_input, timeout=90)
            arts = res.get("articles", [])
            print(f"  -> Successfully transcribed {len(arts)} article(s).")
            for a in arts:
                a["source"] = "Indian Express"
                all_extracted_articles.append(a)

            # Update continuations
            open_continuations_carried = res.get("open_continuations_out", [])
            if open_continuations_carried:
                print(f"  -> Carried forward {len(open_continuations_carried)} open continuation(s) to next batch.")
        except Exception as e:
            print(f"  [ERROR] GLM batch call failed ({e}). Retrying with trimmed excerpt...")
            try:
                res = call_glm_extraction(prompt_input[:18000], timeout=90)
                arts = res.get("articles", [])
                for a in arts:
                    a["source"] = "Indian Express"
                    all_extracted_articles.append(a)
                print(f"  -> Transcribed {len(arts)} article(s) on retry.")
            except Exception as e2:
                print(f"  [FATAL] Batch {b['batch_id']} failed on retry: {e2}")

    # Attach PIB full texts for approved PIB releases
    pib_allowed = [x for x in filter_results if x.get("source") == "PIB" and x.get("decision") == "ALLOWED"]
    pib_dir = ROOT_DIR / "downloads" / TARGET_PIB_DATE / "pib_national"
    for part in pib_allowed:
        doc_id = str(part.get("document_id") or "")
        matches = list(pib_dir.glob(f"*{doc_id}*.json"))
        if matches and matches[0].exists():
            try:
                raw_d = json.loads(matches[0].read_text(encoding="utf-8"))
                all_extracted_articles.append({
                    "article_id": f"PIB_{doc_id}",
                    "printed_page": f"PIB PRID {doc_id}",
                    "headline": raw_d.get("headline") or raw_d.get("title") or part.get("headline", ""),
                    "subheadline": "",
                    "byline": raw_d.get("section") or "Press Information Bureau",
                    "dateline": TARGET_PIB_DATE,
                    "body": raw_d.get("full_text") or raw_d.get("raw_text") or "",
                    "category": part.get("category", "Government Schemes"),
                    "part": "full",
                    "status": "complete",
                    "source": "PIB",
                })
            except Exception:
                pass

    # Save complete extracted corpus JSON
    ext_dir = DATA_DIR / "extracted_articles" / TARGET_IE_DATE
    ext_dir.mkdir(parents=True, exist_ok=True)
    out_json = ext_dir / "extracted_articles_glm.json"
    out_json.write_text(json.dumps(all_extracted_articles, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n[SUCCESS] Saved {len(all_extracted_articles)} total extracted articles to {out_json}")

    # Generate colored verification PDF
    from src.pipeline.article_extractor import generate_extracted_pdf
    out_dir = OUTPUTS_DIR / TARGET_IE_DATE
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = out_dir / "extracted_articles_glm.pdf"
    
    # Format articles for PDF generator (normalize 'body' to 'full_text')
    formatted_arts = []
    for a in all_extracted_articles:
        item = dict(a)
        if "body" in item and not item.get("full_text"):
            item["full_text"] = item["body"]
        formatted_arts.append(item)
        
    generate_extracted_pdf("glm", "Z.AI GLM-5.3-Flash (Reasoning: High)", formatted_arts, pdf_path)
    print(f"[SUCCESS] Verification PDF generated: {pdf_path}")

    return all_extracted_articles, out_json


if __name__ == "__main__":
    filter_res, excel_p, csv_p = run_deepseek_filtering()
    extracted_res, json_p = run_glm_extraction_3page_batches(filter_res)
